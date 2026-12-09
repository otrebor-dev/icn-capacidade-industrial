"""Vitrine pública (estilo iFood): impressoras disponíveis, preço por hora e região."""

from datetime import date

from fastapi import APIRouter, Query

from icn_backend.deps import NowDep, SettingsDep, StoreDep
from icn_backend.models import OPEN_STATES, MachineKind, Printer, PublicPrinter, Slot
from icn_backend.scheduling import free_slots
from icn_backend.store import NotFound

router = APIRouter(prefix="/marketplace", tags=["vitrine"])


def _public(p: Printer, now, online_after_s: int, issues_invoice: bool, photo_url: str | None = None) -> PublicPrinter:
    online = (
        p.last_seen is not None
        and (now - p.last_seen).total_seconds() < online_after_s
        and p.status is not None
        and p.status.state != "offline"
    )
    assert p.price_per_hour is not None and p.region is not None
    return PublicPrinter(
        printer_id=p.printer_id,
        photo_url=photo_url,
        name=p.name,
        kind=p.kind,
        model=p.model,
        build_volume=p.build_volume,
        materials=p.materials,
        nozzle_mm=p.nozzle_mm,
        description=p.description,
        price_per_hour=p.price_per_hour,
        region=p.region,
        availability=p.availability,
        online=online,
        state=p.status.state.value if p.status else None,
        issues_invoice=issues_invoice,
    )


def _issues_invoice(store, owner_id: str, cache: dict[str, bool] | None = None) -> bool:
    """Fornecedor com CNPJ cadastrado em Empresa pode emitir a NFS-e que clientes com ERP exigem."""
    if cache is not None and owner_id in cache:
        return cache[owner_id]
    value = store.get_company(owner_id).cnpj is not None
    if cache is not None:
        cache[owner_id] = value
    return value


@router.get("/printers")
def search(
    store: StoreDep,
    settings: SettingsDep,
    now: NowDep,
    state: str | None = Query(None, min_length=2, max_length=2, description="UF"),
    city: str | None = None,
    material: str | None = None,
    kind: MachineKind | None = None,
    max_price: int | None = Query(None, ge=1),
    online: bool | None = None,
) -> list[PublicPrinter]:
    results = []
    issuers: dict[str, bool] = {}
    for p in store.published_printers():
        if p.price_per_hour is None or p.region is None:
            continue
        if state and p.region.state != state.upper():
            continue
        if city and p.region.city.casefold() != city.casefold():
            continue
        if material and material.casefold() not in {m.casefold() for m in p.materials}:
            continue
        if kind and p.kind != kind:
            continue
        if max_price and p.price_per_hour > max_price:
            continue
        photo_url = store.printer_photo_url(p.photo_key) if p.photo_key else None
        view = _public(p, now, settings.online_after_s, _issues_invoice(store, p.owner_id, issuers), photo_url)
        if online is not None and view.online != online:
            continue
        results.append(view)
    return sorted(results, key=lambda v: (not v.online, v.price_per_hour, v.name))


def _published(store, printer_id: str) -> Printer:
    printer, _ = store.get_printer(printer_id)
    if not printer.published:
        raise NotFound(f"impressora {printer_id} não encontrada")
    return printer


@router.get("/printers/{printer_id}")
def detail(printer_id: str, store: StoreDep, settings: SettingsDep, now: NowDep) -> PublicPrinter:
    printer = _published(store, printer_id)
    photo_url = store.printer_photo_url(printer.photo_key) if printer.photo_key else None
    return _public(printer, now, settings.online_after_s, _issues_invoice(store, printer.owner_id), photo_url)


@router.get("/printers/{printer_id}/slots")
def slots(printer_id: str, day: date, store: StoreDep, now: NowDep) -> list[Slot]:
    """Blocos de 30 min livres no dia (data local de São Paulo, AAAA-MM-DD)."""
    printer = _published(store, printer_id)
    taken = [r for r in store.reservations_for_printer(printer_id) if r.state in OPEN_STATES]
    return free_slots(day, printer.availability, taken, now)
