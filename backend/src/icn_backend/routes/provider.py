"""Área do fornecedor: conectores, impressoras, agenda e reservas recebidas."""

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from icn_backend import catalog
from icn_backend.deps import NowDep, StoreDep, UserDep, own_connector, own_printer
from icn_backend.lifecycle import expire_overdue
from icn_backend.models import OPEN_STATES, Connector, Printer, PrinterUpdate, Reservation
from icn_backend.store import Conflict, NotFound

router = APIRouter(tags=["fornecedor"])
MAX_PRINTER_PHOTO_BYTES = 5 * 1024 * 1024
PHOTO_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


class ConnectorView(BaseModel):
    connector: Connector
    online: bool
    printers: list[Printer]


class ConnectorRename(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class ProviderPrinter(Printer):
    photo_url: str | None = None


def _online(last_seen, now, limit_s: int = 90) -> bool:
    return last_seen is not None and (now - last_seen).total_seconds() < limit_s


@router.get("/connectors")
def my_connectors(user: UserDep, store: StoreDep, now: NowDep) -> list[ConnectorView]:
    return [
        ConnectorView(connector=c, online=_online(c.last_seen, now), printers=store.printers_for_connector(c.connector_id))
        for c in store.connectors_for_owner(user.user_id)
    ]


@router.patch("/connectors/{connector_id}")
def rename_connector(connector_id: str, body: ConnectorRename, user: UserDep, store: StoreDep) -> Connector:
    connector = own_connector(store, connector_id, user).model_copy(update={"name": body.name})
    store.save_connector(connector)
    return connector


@router.delete("/connectors/{connector_id}", status_code=204)
def delete_connector(connector_id: str, user: UserDep, store: StoreDep) -> Response:
    own_connector(store, connector_id, user)
    if any(r.state in OPEN_STATES for r in store.reservations_for_connector(connector_id)):
        raise Conflict("há reservas abertas em impressoras deste conector")
    for printer in store.printers_for_connector(connector_id):
        store.delete_printer(printer.printer_id)
        if printer.photo_key:
            store.delete_printer_photo(printer.photo_key)
    store.delete_connector(connector_id)
    return Response(status_code=204)


@router.get("/printers/mine")
def my_printers(user: UserDep, store: StoreDep) -> list[ProviderPrinter]:
    return [
        ProviderPrinter(
            **printer.model_dump(),
            photo_url=store.printer_photo_url(printer.photo_key) if printer.photo_key else None,
        )
        for printer in store.printers_for_owner(user.user_id)
    ]


@router.post("/printers/{printer_id}/photo")
async def upload_printer_photo(
    printer_id: str,
    user: UserDep,
    store: StoreDep,
    photo: UploadFile = File(...),
) -> dict[str, str]:
    printer, _ = own_printer(store, printer_id, user)
    content_type = photo.content_type or ""
    if content_type not in PHOTO_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="use uma imagem JPEG, PNG ou WebP")

    content = await photo.read(MAX_PRINTER_PHOTO_BYTES + 1)
    if len(content) > MAX_PRINTER_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="a imagem deve ter no máximo 5 MB")
    if not _is_image(content, content_type):
        raise HTTPException(status_code=415, detail="o arquivo não corresponde ao formato de imagem informado")

    key = store.save_printer_photo(printer_id, content, content_type)
    updated = printer.model_copy(update={"photo_key": key})
    store.save_printer(updated)
    return {"photo_url": store.printer_photo_url(key)}


def _is_image(content: bytes, content_type: str) -> bool:
    if content_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    return content.startswith(b"RIFF") and content[8:12] == b"WEBP"


@router.patch("/printers/{printer_id}")
def update_printer(printer_id: str, body: PrinterUpdate, user: UserDep, store: StoreDep) -> Printer:
    printer, _ = own_printer(store, printer_id, user)
    if body.model_id and catalog.get(body.model_id) is None:
        raise NotFound(f"modelo {body.model_id} não está no catálogo")
    # revalida o objeto inteiro (model_copy não valida os campos novos)
    updated = Printer.model_validate({**printer.model_dump(), **body.model_dump(exclude_unset=True)})
    if updated.published:
        missing = [
            label
            for label, ok in (
                ("preço por hora", updated.price_per_hour),
                ("região", updated.region),
                ("agenda de disponibilidade", updated.availability),
            )
            if not ok
        ]
        if missing:
            raise Conflict(f"para publicar, preencha: {', '.join(missing)}")
    store.save_printer(updated)
    return updated


@router.delete("/printers/{printer_id}", status_code=204)
def delete_printer(printer_id: str, user: UserDep, store: StoreDep) -> Response:
    printer, _ = own_printer(store, printer_id, user)
    if any(r.state in OPEN_STATES for r in store.reservations_for_printer(printer_id)):
        raise Conflict("a impressora tem reservas abertas")
    store.delete_printer(printer_id)
    if printer.photo_key:
        store.delete_printer_photo(printer.photo_key)
    return Response(status_code=204)


@router.get("/printers/{printer_id}/reservations")
def printer_reservations(printer_id: str, user: UserDep, store: StoreDep, now: NowDep) -> list[Reservation]:
    """Agenda do fornecedor: reservas recebidas pela impressora."""
    own_printer(store, printer_id, user)
    return expire_overdue(store, store.reservations_for_printer(printer_id), now)
