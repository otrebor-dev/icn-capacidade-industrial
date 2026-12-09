"""Área do consumidor: reservar horário, enviar o G-code, acompanhar e cancelar."""

import uuid
from datetime import UTC

from fastapi import APIRouter, HTTPException, Response

from icn_backend import billing, invoices
from icn_backend.deps import NowDep, SettingsDep, StoreDep, UserDep, WebhooksDep
from icn_backend.gcode import GcodeRejected
from icn_backend.inspection import inspect
from icn_backend.lifecycle import expire_overdue
from icn_backend.models import (
    AT_MACHINE,
    OPEN_STATES,
    InvoiceCheck,
    InvoiceSubmit,
    Reservation,
    ReservationChatMessage,
    ReservationChatMessageCreate,
    ReservationCreate,
    ReservationCreated,
    ReservationState,
)
from icn_backend.scheduling import ScheduleError, cost, overlaps, validate_slot
from icn_backend.store import Conflict, NotFound, Store

router = APIRouter(prefix="/reservations", tags=["consumidor"])


def _visible(store: Store, reservation_id: str, user_id: str) -> Reservation:
    r = store.get_reservation(reservation_id)
    if user_id not in (r.consumer_id, r.provider_id):
        raise NotFound(f"reserva {reservation_id} não encontrada")
    return r


@router.post("", status_code=201)
def create(body: ReservationCreate, user: UserDep, store: StoreDep, settings: SettingsDep, now: NowDep) -> ReservationCreated:
    """Reserva o horário e bloqueia os créditos.

    Com `upload_id` (arquivo já enviado em POST /uploads), o arquivo é conferido
    contra o horário antes de qualquer crédito ser bloqueado e a reserva já nasce
    pronta. Sem ele, devolve a URL para enviar o arquivo e depois chamar submit."""
    printer, version = store.get_printer(body.printer_id)
    if not printer.published or printer.price_per_hour is None:
        raise NotFound(f"impressora {body.printer_id} não encontrada")
    validate_slot(body.start, body.end, printer.availability, now)
    open_reservations = [r for r in store.reservations_for_printer(printer.printer_id) if r.state in OPEN_STATES]
    if clash := overlaps(body.start, body.end, open_reservations):
        raise ScheduleError(f"horário ocupado ({clash.start:%H:%M}–{clash.end:%H:%M} UTC)")
    reservation = Reservation(
        reservation_id=uuid.uuid4().hex,
        printer_id=printer.printer_id,
        connector_id=printer.connector_id,
        provider_id=printer.owner_id,
        consumer_id=user.user_id,
        start=body.start,
        end=body.end,
        cost=cost(printer.price_per_hour, body.start, body.end),
        state=ReservationState.BOOKED,
        file_name=body.file_name,
        requires_invoice=store.get_company(user.user_id).requires_invoice,
        created_at=now,
        updated_at=now,
    )
    if body.upload_id is None:
        store.book(reservation, version)
        return ReservationCreated(
            reservation=reservation,
            upload_url=store.upload_url(reservation),
            upload_expires_in_s=settings.upload_url_ttl_s,
        )
    source = store.upload_key(user.user_id, body.upload_id)
    found = inspect(store, source, printer, body.start, body.end)
    if found.problems:
        raise GcodeRejected("; ".join(found.problems))
    reservation = reservation.model_copy(
        update={
            "state": ReservationState.READY,
            "file_size": found.size,
            "file_sha256": found.sha256,
            "analysis": found.analysis,
        }
    )
    store.copy_to_reservation(source, reservation)  # antes de reservar: se o book falhar, a cópia expira sozinha
    store.book(reservation, version)
    return ReservationCreated(reservation=reservation)


@router.post("/{reservation_id}/upload-url")
def new_upload_url(reservation_id: str, user: UserDep, store: StoreDep, settings: SettingsDep) -> dict:
    """Nova URL de upload, caso a primeira tenha expirado."""
    r = store.get_reservation(reservation_id)
    if r.consumer_id != user.user_id:
        raise NotFound(f"reserva {reservation_id} não encontrada")
    if r.state is not ReservationState.BOOKED:
        raise Conflict(f"a reserva já está em '{r.state}'")
    return {"upload_url": store.upload_url(r), "upload_expires_in_s": settings.upload_url_ttl_s}


@router.post("/{reservation_id}/submit")
def submit(reservation_id: str, user: UserDep, store: StoreDep, now: NowDep) -> Reservation:
    """Depois do PUT na URL de upload: confere o arquivo e deixa a reserva pronta.

    Lê o G-code e recusa (422, reserva continua esperando outro arquivo) se a peça
    não cabe na mesa ou se o tempo estimado passa do horário reservado."""
    r = store.get_reservation(reservation_id)
    if r.consumer_id != user.user_id:
        raise NotFound(f"reserva {reservation_id} não encontrada")
    if r.state is not ReservationState.BOOKED:
        raise Conflict(f"a reserva já está em '{r.state}'")
    printer, _ = store.get_printer(r.printer_id)
    found = inspect(store, store.gcode_key(r), printer, r.start, r.end)
    if found.problems:
        raise GcodeRejected("; ".join(found.problems))
    ready = r.model_copy(
        update={
            "file_size": found.size,
            "file_sha256": found.sha256,
            "analysis": found.analysis,
            "state": ReservationState.READY,
            "updated_at": now,
        }
    )
    store.save_reservation(ready, expected={ReservationState.BOOKED})
    return ready


@router.get("")
def mine(user: UserDep, store: StoreDep, now: NowDep) -> list[Reservation]:
    return expire_overdue(store, store.reservations_for_consumer(user.user_id), now)


@router.get("/{reservation_id}")
def get(reservation_id: str, user: UserDep, store: StoreDep, now: NowDep) -> Reservation:
    return expire_overdue(store, [_visible(store, reservation_id, user.user_id)], now)[0]


@router.get("/{reservation_id}/gcode")
def gcode_download(reservation_id: str, user: UserDep, store: StoreDep) -> dict[str, str]:
    """URL temporária do G-code para o consumidor ou fornecedor da reserva."""
    reservation = _visible(store, reservation_id, user.user_id)
    if not reservation.file_sha256:
        raise NotFound("o G-code ainda não foi enviado e conferido")
    return {"download_url": store.download_url(reservation)}


@router.get("/{reservation_id}/chat", response_model=list[ReservationChatMessage])
def chat_messages(reservation_id: str, user: UserDep, store: StoreDep) -> list[ReservationChatMessage]:
    _visible(store, reservation_id, user.user_id)
    return store.chat_messages(reservation_id)


@router.post("/{reservation_id}/chat", response_model=ReservationChatMessage, status_code=201)
def send_chat_message(
    reservation_id: str,
    body: ReservationChatMessageCreate,
    user: UserDep,
    store: StoreDep,
    now: NowDep,
) -> ReservationChatMessage:
    reservation = _visible(store, reservation_id, user.user_id)
    created_at = now.astimezone(UTC)
    message = ReservationChatMessage(
        reservation_id=reservation_id,
        message_id=f"{created_at.isoformat()}#{uuid.uuid4().hex}",
        sender_id=user.user_id,
        sender_role="consumer" if user.user_id == reservation.consumer_id else "provider",
        content=body.content,
        created_at=created_at,
    )
    store.create_chat_message(message)
    return message


@router.post("/{reservation_id}/cancel")
def cancel(reservation_id: str, user: UserDep, store: StoreDep, now: NowDep) -> Reservation:
    """Consumidor ou fornecedor cancelam. Antes de a máquina começar, os créditos
    voltam na hora; se já estiver na máquina, ela recebe o pedido no heartbeat."""
    r = _visible(store, reservation_id, user.user_id)
    if r.state in (ReservationState.BOOKED, ReservationState.READY):
        cancelled = r.model_copy(update={"state": ReservationState.CANCELLED, "updated_at": now})
        store.settle(cancelled, expected={r.state}, pay_provider=False)
        return cancelled
    if r.state in AT_MACHINE:
        flagged = r.model_copy(update={"cancel_requested": True, "updated_at": now})
        store.save_reservation(flagged, expected={r.state})
        return flagged
    if r.state is ReservationState.AWAITING_INVOICE:
        raise Conflict("a impressão já foi concluída; a reserva espera a nota fiscal do fornecedor")
    raise Conflict(f"a reserva já terminou ('{r.state}')")


def _as_provider(store: Store, reservation_id: str, user_id: str) -> Reservation:
    r = store.get_reservation(reservation_id)
    if r.provider_id != user_id:
        raise NotFound(f"reserva {reservation_id} não encontrada")
    return r


@router.post("/{reservation_id}/invoice")
def submit_invoice(
    reservation_id: str, body: InvoiceSubmit, user: UserDep, store: StoreDep, webhooks: WebhooksDep, now: NowDep
) -> InvoiceCheck:
    """O fornecedor envia o XML da NFS-e emitida. Se a nota bater, o pagamento sai."""
    r = _as_provider(store, reservation_id, user.user_id)
    return billing.submit_invoice(store, webhooks, r, body.xml, "site", now)


@router.get("/{reservation_id}/invoice-sample")
def invoice_sample(reservation_id: str, user: UserDep, store: StoreDep, settings: SettingsDep, now: NowDep) -> Response:
    """Demonstração: NFS-e de homologação já preenchida com os dados do pedido."""
    if settings.payments_mode != "simulated":
        raise HTTPException(404, "só no modo de demonstração")
    r = _as_provider(store, reservation_id, user.user_id)
    if r.invoice_request is None:
        raise Conflict("a reserva não está esperando nota fiscal")
    xml = invoices.sample_xml(r, r.invoice_request, now)
    name = f"nfse-exemplo-{invoices.reference(r)}.xml"
    return Response(xml, media_type="application/xml", headers={"Content-Disposition": f'attachment; filename="{name}"'})
