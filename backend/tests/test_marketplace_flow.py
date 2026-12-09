"""Fluxo principal: fornecedor pareia e publica, consumidor reserva, máquina imprime, créditos liquidam."""

import hashlib

from icn_connector.models import MachineKind, MachineState, MachineStatus

from conftest import agent, user
from helpers import (
    CONSUMER,
    GCODE,
    PROVIDER,
    add_printer,
    book,
    buy,
    pair_connector,
    provider_with_printer,
    publish,
    receipt_for,
    upload_and_submit,
    wallet,
)

START, END = "2026-11-16T14:00:00-03:00", "2026-11-16T16:00:00-03:00"  # segunda, 2 h


def status(state=MachineState.IDLE) -> dict:
    return MachineStatus(machine_id="local", kind=MachineKind.PRINTER_3D, adapter="moonraker", state=state).model_dump(
        mode="json"
    )


def test_pairing_and_provider_area(client):
    key = pair_connector(client, name="Oficina")
    add_printer(client, key, "k1")
    add_printer(client, key, "ender3")

    views = client.get("/connectors", headers=user(PROVIDER)).json()
    assert len(views) == 1
    assert views[0]["connector"]["name"] == "Oficina"
    assert {p["local_id"] for p in views[0]["printers"]} == {"k1", "ender3"}
    assert views[0]["online"] is False

    client.post("/agent/heartbeat", json={"version": "0.2.0", "printers": [{"local_id": "k1", "status": status()}]}, headers=agent(key))
    views = client.get("/connectors", headers=user(PROVIDER)).json()
    assert views[0]["online"] is True
    k1 = next(p for p in views[0]["printers"] if p["local_id"] == "k1")
    assert k1["status"]["state"] == "idle"
    assert k1["status"]["machine_id"] == k1["printer_id"]

    # outro usuário não vê nem edita
    assert client.get("/connectors", headers=user("intruso")).json() == []
    assert client.patch(f"/printers/{k1['printer_id']}", json={"name": "x"}, headers=user("intruso")).status_code == 404


def test_pairing_codes_are_single_use(client):
    start = client.post("/pair/start").json()
    client.post("/pair/confirm", json={"user_code": start["user_code"]}, headers=user(PROVIDER))
    assert client.post("/pair/poll", json={"device_code": start["device_code"]}).status_code == 200
    assert client.post("/pair/poll", json={"device_code": start["device_code"]}).status_code == 409
    again = client.post("/pair/confirm", json={"user_code": start["user_code"]}, headers=user("outro"))
    assert again.status_code == 404
    assert client.post("/pair/poll", json={"device_code": "inventado"}).status_code == 404


def test_publish_requires_details(client):
    key = pair_connector(client)
    printer = add_printer(client, key)
    r = client.patch(f"/printers/{printer['printer_id']}", json={"published": True}, headers=user(PROVIDER))
    assert r.status_code == 409
    assert "preço por hora" in r.json()["detail"]
    # conector reenviando dados não apaga o que o dono preencheu
    publish(client, printer["printer_id"])
    client.put("/agent/printers/k1", json={"local_id": "k1", "name": "K1", "adapter": "creality", "model": ""}, headers=agent(key))
    mine = client.get("/printers/mine", headers=user(PROVIDER)).json()[0]
    assert mine["model"] == "Creality K1" and mine["price_per_hour"] == 10 and mine["published"] is True


def test_marketplace_filters(client):
    key = pair_connector(client)
    sp = add_printer(client, key, "sp")
    rio = add_printer(client, key, "rio")
    draft = add_printer(client, key, "rascunho")
    publish(client, sp["printer_id"], price=10)
    client.patch(
        f"/printers/{rio['printer_id']}",
        json={
            "price_per_hour": 25,
            "region": {"city": "Rio de Janeiro", "state": "RJ"},
            "materials": ["ABS"],
            "availability": [{"weekday": 0, "start": "08:00", "end": "12:00"}],
            "published": True,
        },
        headers=user(PROVIDER),
    )
    client.post("/agent/heartbeat", json={"printers": [{"local_id": "rio", "status": status()}]}, headers=agent(key))

    all_ = client.get("/marketplace/printers").json()  # vitrine é pública
    assert [p["printer_id"] for p in all_] == [rio["printer_id"], sp["printer_id"]]  # online primeiro
    assert draft["printer_id"] not in {p["printer_id"] for p in all_}
    assert [p["printer_id"] for p in client.get("/marketplace/printers?state=sp").json()] == [sp["printer_id"]]
    assert [p["printer_id"] for p in client.get("/marketplace/printers?material=abs").json()] == [rio["printer_id"]]
    assert [p["printer_id"] for p in client.get("/marketplace/printers?max_price=15").json()] == [sp["printer_id"]]
    assert [p["printer_id"] for p in client.get("/marketplace/printers?online=true").json()] == [rio["printer_id"]]
    assert client.get(f"/marketplace/printers/{draft['printer_id']}").status_code == 404


def test_provider_photo_upload_is_visible_in_marketplace(client, aws):
    key = pair_connector(client)
    printer = add_printer(client, key)
    publish(client, printer["printer_id"])
    image = b"\x89PNG\r\n\x1a\n" + b"test-image-data"

    uploaded = client.post(
        f"/printers/{printer['printer_id']}/photo",
        files={"photo": ("machine.png", image, "image/png")},
        headers=user(PROVIDER),
    )
    assert uploaded.status_code == 200, uploaded.text
    assert "X-Amz-Signature" in uploaded.json()["photo_url"]

    saved = client.get("/printers/mine", headers=user(PROVIDER)).json()[0]
    assert saved["photo_key"] == f"printer-photos/{printer['printer_id']}/image"
    assert "X-Amz-Signature" in saved["photo_url"]
    stored = aws.client("s3").get_object(Bucket="t-gcode", Key=saved["photo_key"])
    assert stored["Body"].read() == image
    assert stored["ContentType"] == "image/png"

    listing = client.get("/marketplace/printers").json()[0]
    detail = client.get(f"/marketplace/printers/{printer['printer_id']}").json()
    assert "X-Amz-Signature" in listing["photo_url"]
    assert "X-Amz-Signature" in detail["photo_url"]


def test_provider_photo_upload_rejects_non_images_and_other_owners(client):
    key = pair_connector(client)
    printer = add_printer(client, key)

    rejected = client.post(
        f"/printers/{printer['printer_id']}/photo",
        files={"photo": ("machine.png", b"not an image", "image/png")},
        headers=user(PROVIDER),
    )
    assert rejected.status_code == 415
    oversized = client.post(
        f"/printers/{printer['printer_id']}/photo",
        files={"photo": ("machine.png", b"\x89PNG\r\n\x1a\n" + bytes(5 * 1024 * 1024), "image/png")},
        headers=user(PROVIDER),
    )
    assert oversized.status_code == 413
    assert client.post(
        f"/printers/{printer['printer_id']}/photo",
        files={"photo": ("machine.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        headers=user("intruso"),
    ).status_code == 404


def test_slots_exclude_past_and_booked(client):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    book(client, printer["printer_id"], START, END)
    slots = client.get(f"/marketplace/printers/{printer['printer_id']}/slots?day=2026-11-16").json()
    starts = [s["start"][11:16] for s in slots]  # UTC
    assert starts[0] == "13:00"  # 10:00 em SP (agora)
    assert "17:00" not in starts and "18:30" not in starts  # 14:00–16:00 SP reservado
    assert starts[-1] == "20:30"  # último bloco 17:30–18:00 SP
    assert client.get(f"/marketplace/printers/{printer['printer_id']}/slots?day=2026-11-21").json() == []  # sábado


def test_full_reservation_lifecycle_pays_provider(client, aws, clock):
    key, printer = provider_with_printer(client)
    buy(client, 100)

    r = book(client, printer["printer_id"], START, END)
    assert r.status_code == 201, r.text
    reservation = r.json()["reservation"]
    assert reservation["cost"] == 20  # 2 h x 10 créditos
    assert "X-Amz-Signature" in r.json()["upload_url"]
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 80, "held": 20}
    rid = reservation["reservation_id"]

    ready = upload_and_submit(client, aws, rid)
    assert ready["state"] == "ready"
    assert ready["file_sha256"] == hashlib.sha256(GCODE).hexdigest()

    # antes do horário, o conector não recebe nada
    assert client.get("/agent/jobs/next", headers=agent(key)).status_code == 204
    clock.advance(hours=3, minutes=59)  # 13:59 SP, dentro da antecedência de 2 min
    job = client.get("/agent/jobs/next", headers=agent(key))
    assert job.status_code == 200, job.text
    job = job.json()
    assert job["reservation_id"] == rid and job["printer_local_id"] == "k1"
    assert client.get("/agent/jobs/next", headers=agent(key)).status_code == 204  # não duplica

    assert client.post(f"/agent/jobs/{rid}/started", headers=agent(key)).json()["state"] == "running"
    check = client.post(
        f"/agent/jobs/{rid}/receipt",
        json=receipt_for(rid, printer["printer_id"], job["file_sha256"]),
        headers=agent(key),
    ).json()
    assert check["valid"] is True

    assert client.get(f"/reservations/{rid}", headers=user(CONSUMER)).json()["state"] == "completed"
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 80, "held": 0}
    assert wallet(client, PROVIDER) == {"user_id": PROVIDER, "balance": 20, "held": 0}
    kinds = [e["kind"] for e in client.get("/wallet", headers=user(PROVIDER)).json()["entries"]]
    assert kinds == ["earn"]
    assert client.get(f"/public/receipts/{rid}").json()["valid"] is True
    assert [x["reservation_id"] for x in client.get(f"/printers/{printer['printer_id']}/reservations", headers=user(PROVIDER)).json()] == [rid]


def test_gcode_download_is_only_available_to_reservation_parties(client, aws):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]

    unavailable = client.get(f"/reservations/{rid}/gcode", headers=user(PROVIDER))
    assert unavailable.status_code == 404

    upload_and_submit(client, aws, rid)
    provider_url = client.get(f"/reservations/{rid}/gcode", headers=user(PROVIDER))
    consumer_url = client.get(f"/reservations/{rid}/gcode", headers=user(CONSUMER))
    assert provider_url.status_code == consumer_url.status_code == 200
    assert "X-Amz-Signature" in provider_url.json()["download_url"]
    assert client.get(f"/reservations/{rid}/gcode", headers=user("intruso")).status_code == 404


def test_reservation_chat_is_shared_only_with_consumer_and_provider(client, clock):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]

    sent = client.post(f"/reservations/{rid}/chat", json={"content": "  Olá, tudo bem?  "}, headers=user(CONSUMER))
    assert sent.status_code == 201
    assert sent.json()["content"] == "Olá, tudo bem?"
    assert sent.json()["sender_role"] == "consumer"

    clock.advance(seconds=1)
    reply = client.post(f"/reservations/{rid}/chat", json={"content": "Tudo certo!"}, headers=user(PROVIDER))
    assert reply.status_code == 201
    assert reply.json()["sender_role"] == "provider"

    consumer_chat = client.get(f"/reservations/{rid}/chat", headers=user(CONSUMER))
    provider_chat = client.get(f"/reservations/{rid}/chat", headers=user(PROVIDER))
    assert [message["content"] for message in consumer_chat.json()] == ["Olá, tudo bem?", "Tudo certo!"]
    assert provider_chat.json() == consumer_chat.json()
    assert client.get(f"/reservations/{rid}/chat", headers=user("intruso")).status_code == 404
    assert client.post(f"/reservations/{rid}/chat", json={"content": "   "}, headers=user(CONSUMER)).status_code == 422
    assert client.post(
        f"/reservations/{rid}/chat", json={"content": "x" * 2001}, headers=user(CONSUMER)
    ).status_code == 422


def test_invalid_receipt_refunds_consumer(client, aws, clock):
    key, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    upload_and_submit(client, aws, rid)
    clock.advance(hours=4)
    client.get("/agent/jobs/next", headers=agent(key))
    check = client.post(
        f"/agent/jobs/{rid}/receipt", json=receipt_for(rid, printer["printer_id"], "00" * 32), headers=agent(key)
    ).json()
    assert check["valid"] is False
    assert client.get(f"/reservations/{rid}", headers=user(CONSUMER)).json()["state"] == "failed"
    assert wallet(client, CONSUMER)["balance"] == 100
    assert wallet(client, PROVIDER)["balance"] == 0


def test_booking_rules(client):
    _, printer = provider_with_printer(client)
    pid = printer["printer_id"]
    assert book(client, pid, START, END).status_code == 402  # sem créditos
    buy(client, 100)
    assert book(client, pid, "2026-11-16T07:00:00-03:00", "2026-11-16T09:00:00-03:00").status_code == 422  # fora da agenda
    assert book(client, pid, "2026-11-16T14:15:00-03:00", "2026-11-16T15:00:00-03:00").status_code == 422  # não é bloco de 30
    assert book(client, pid, "2026-11-16T09:00:00-03:00", "2026-11-16T09:30:00-03:00").status_code == 422  # já passou
    assert book(client, pid, START, END).status_code == 201
    clash = book(client, pid, "2026-11-16T15:00:00-03:00", "2026-11-16T17:00:00-03:00", who="outro")
    assert clash.status_code in (402, 422)
    buy(client, 100, who="outro")
    clash = book(client, pid, "2026-11-16T15:00:00-03:00", "2026-11-16T17:00:00-03:00", who="outro")
    assert clash.status_code == 422 and "ocupado" in clash.json()["detail"]
    assert book(client, pid, END, "2026-11-16T17:00:00-03:00", who="outro").status_code == 201  # encosta, não sobrepõe


def test_cancel_before_start_refunds(client):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    r = client.post(f"/reservations/{rid}/cancel", headers=user(CONSUMER))
    assert r.json()["state"] == "cancelled"
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 100, "held": 0}
    assert client.post(f"/reservations/{rid}/cancel", headers=user(CONSUMER)).status_code == 409


def test_cancel_at_machine_goes_through_heartbeat(client, aws, clock):
    key, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    upload_and_submit(client, aws, rid)
    clock.advance(hours=4)
    job = client.get("/agent/jobs/next", headers=agent(key)).json()
    client.post(f"/agent/jobs/{rid}/started", headers=agent(key))

    assert client.post(f"/reservations/{rid}/cancel", headers=user(PROVIDER)).json()["cancel_requested"] is True
    reply = client.post("/agent/heartbeat", json={"printers": []}, headers=agent(key)).json()
    assert reply == {"cancel_reservation_ids": [rid]}
    client.post(
        f"/agent/jobs/{rid}/receipt",
        json=receipt_for(rid, printer["printer_id"], job["file_sha256"], outcome="cancelled"),
        headers=agent(key),
    )
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 100, "held": 0}


def test_unused_reservation_expires_with_refund(client, clock):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    clock.advance(hours=7)  # 17:00 SP, reserva acabou sem G-code
    assert client.get("/reservations", headers=user(CONSUMER)).json()[0]["state"] == "cancelled"
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 100, "held": 0}
    assert client.get(f"/reservations/{rid}", headers=user(CONSUMER)).json()["state"] == "cancelled"


def test_connector_cannot_touch_other_connectors_reservation(client, aws, clock):
    _, printer = provider_with_printer(client)
    other_key = pair_connector(client, owner="outro_fornecedor")
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    upload_and_submit(client, aws, rid)
    clock.advance(hours=4)
    assert client.get("/agent/jobs/next", headers=agent(other_key)).status_code == 204
    assert client.post(f"/agent/jobs/{rid}/started", headers=agent(other_key)).status_code == 404


def test_cannot_delete_printer_with_open_reservation(client):
    _, printer = provider_with_printer(client)
    buy(client, 100)
    book(client, printer["printer_id"], START, END)
    assert client.delete(f"/printers/{printer['printer_id']}", headers=user(PROVIDER)).status_code == 409


def test_stale_booking_version_conflicts(client, store):
    """Duas reservas simultâneas: a segunda transação falha em vez de sobrepor."""
    from datetime import datetime

    from icn_backend.models import Reservation, ReservationState
    from icn_backend.store import Conflict

    _, printer = provider_with_printer(client)
    buy(client, 100)
    _, version = store.get_printer(printer["printer_id"])
    book(client, printer["printer_id"], START, END)  # incrementa a versão
    late = Reservation(
        reservation_id="r2",
        printer_id=printer["printer_id"],
        connector_id=printer["connector_id"],
        provider_id=PROVIDER,
        consumer_id=CONSUMER,
        start=datetime.fromisoformat(START),
        end=datetime.fromisoformat(END),
        cost=20,
        state=ReservationState.BOOKED,
        file_name="x.gcode",
        created_at=datetime.fromisoformat(START),
        updated_at=datetime.fromisoformat(START),
    )
    try:
        store.book(late, version)
        raise AssertionError("deveria ter dado conflito")
    except Conflict:
        pass
    assert wallet(client, CONSUMER) == {"user_id": CONSUMER, "balance": 80, "held": 20}


def test_next_job_only_for_ready_printers(client, aws, clock):
    key, printer = provider_with_printer(client)
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    upload_and_submit(client, aws, rid)
    clock.advance(hours=4)
    assert client.get("/agent/jobs/next?ready=outra", headers=agent(key)).status_code == 204
    job = client.get("/agent/jobs/next?ready=k1&ready=outra", headers=agent(key))
    assert job.status_code == 200 and job.json()["reservation_id"] == rid


def test_submit_reads_gcode_and_rejects_what_does_not_fit(client, aws):
    _, printer = provider_with_printer(client)  # mesa 220×220×250
    buy(client, 100)
    rid = book(client, printer["printer_id"], START, END).json()["reservation"]["reservation_id"]
    s3 = aws.client("s3")
    key = f"reservations/{rid}/peca.gcode"

    def submit(content: bytes):
        s3.put_object(Bucket="t-gcode", Key=key, Body=content)
        return client.post(f"/reservations/{rid}/submit", headers=user(CONSUMER))

    huge = b";TIME:600\nM83\nG0 X0 Y0\nG1 X300 Y0 E5\n"
    r = submit(huge)
    assert r.status_code == 422
    assert "não cabe na mesa" in r.json()["detail"]

    slow = b";TIME:10800\n;Generated with Cura_SteamEngine 5.6.0\nM83\nG0 X10 Y10\nG1 X60 Y10 E5\n"
    r = submit(slow)
    assert r.status_code == 422
    assert r.json()["detail"] == "a impressão está estimada em 3h pelo Cura, mas a reserva tem 2h: reserve mais tempo"
    assert client.get(f"/reservations/{rid}", headers=user(CONSUMER)).json()["state"] == "booked"

    good = b";TIME:6000\n;Generated with Cura_SteamEngine 5.6.0\nM104 S210\nM83\nG0 X10 Y10\nG1 X60 Y40 Z0.2 E5\n"
    r = submit(good)
    assert r.status_code == 200, r.text
    analysis = r.json()["analysis"]
    assert analysis["estimated_s"] == 6000 and analysis["estimate_source"] == "fatiador"
    assert analysis["bounds"]["x_max"] == 60 and analysis["max_nozzle_c"] == 210
    assert analysis["warnings"] == []
    assert r.json()["state"] == "ready"
