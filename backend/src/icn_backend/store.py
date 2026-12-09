"""Persistência: DynamoDB (dados) e S3 (G-codes).

Cada item guarda o documento em JSON no atributo `doc`, mais os campos usados em
chaves, índices e condições. Créditos (carteiras) são números de verdade no
DynamoDB, porque são atualizados atomicamente.

Operações que movem créditos usam TransactWriteItems: ou tudo acontece, ou nada.
"""

import hashlib
import time
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

from icn_connector.models import MachineStatus

from icn_backend.models import (
    Company,
    Connector,
    LedgerEntry,
    Printer,
    PrintTiming,
    Reservation,
    ReservationChatMessage,
    ReservationState,
    Wallet,
)
from icn_backend.settings import Settings

_ser = TypeSerializer()
_des = TypeDeserializer()


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class InsufficientCredits(Exception):
    pass


def _item(**fields: Any) -> dict:
    return {k: _ser.serialize(v) for k, v in fields.items() if v is not None}


def _vals(**fields: Any) -> dict:
    """Valores de expressão (`:nome`) serializados."""
    return {f":{k}": _ser.serialize(v) for k, v in fields.items()}


def _plain(item: dict) -> dict:
    return {k: _des.deserialize(v) for k, v in item.items()}


# campos da impressora gravados em atributos próprios, para que o heartbeat e os
# recibos não sobrescrevam (nem sejam sobrescritos por) edições do dono no `doc`
OUTSIDE_DOC = {"status", "last_seen", "timing"}


def _printer_from(item: dict) -> Printer:
    printer = Printer.model_validate_json(item["doc"])
    if "timing_doc" in item:
        printer.timing = PrintTiming.model_validate_json(item["timing_doc"])
    if "status_doc" in item:
        printer.status = MachineStatus.model_validate_json(item["status_doc"])
        printer.last_seen = datetime.fromisoformat(item["last_seen"])
    return printer


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


class Store:
    def __init__(self, settings: Settings, session: Any = None) -> None:
        session = session or boto3.session.Session()
        region = session.region_name or "us-east-1"
        local = settings.aws_endpoint_url or None
        self.db = session.client("dynamodb", region_name=region, endpoint_url=local)
        # SigV4 + endpoint regional: URLs pré-assinadas que funcionam fora de us-east-1
        self.s3 = session.client(
            "s3",
            region_name=region,
            endpoint_url=local or f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path" if local else "virtual"}),
        )
        self.settings = settings
        self.t = {name: settings.table(name) for name in TABLE_SCHEMAS}
        self.bucket = settings.gcode_bucket

    # ---- utilidades --------------------------------------------------------

    def _get(self, table: str, **key: Any) -> dict | None:
        item = self.db.get_item(TableName=self.t[table], Key=_item(**key), ConsistentRead=True).get("Item")
        return _plain(item) if item else None

    def _query(self, table: str, index: str | None, key: str, value: str, forward: bool = True, **extra) -> list[dict]:
        kwargs: dict[str, Any] = {
            "TableName": self.t[table],
            "KeyConditionExpression": "#k = :v",
            "ExpressionAttributeNames": {"#k": key},
            "ExpressionAttributeValues": {":v": _ser.serialize(value)},
            "ScanIndexForward": forward,
            **extra,
        }
        if index:
            kwargs["IndexName"] = index
        items: list[dict] = []
        while True:
            page = self.db.query(**kwargs)
            items += [_plain(i) for i in page.get("Items", [])]
            if "LastEvaluatedKey" not in page or ("Limit" in kwargs and len(items) >= kwargs["Limit"]):
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def _transact(self, items: list[dict], reasons: dict[int, Exception] | None = None) -> None:
        try:
            self.db.transact_write_items(TransactItems=items)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            for index, code in enumerate(codes):
                if code == "ConditionalCheckFailed" and reasons and index in reasons:
                    raise reasons[index] from exc
            raise Conflict("os dados mudaram durante a operação; tente de novo") from exc

    # ---- pareamento --------------------------------------------------------

    def create_pairing(self, device_hash: str, user_code: str, ttl_s: int) -> None:
        self.db.put_item(
            TableName=self.t["pairings"],
            Item=_item(
                device_hash=device_hash, user_code=user_code, status="pending", expires_at=int(time.time()) + ttl_s
            ),
            ConditionExpression="attribute_not_exists(device_hash)",
        )

    def get_pairing(self, device_hash: str) -> dict | None:
        item = self._get("pairings", device_hash=device_hash)
        if item and item["expires_at"] < time.time():
            return None
        return item

    def find_pairing(self, user_code: str) -> dict | None:
        items = self._query("pairings", "user-code-index", "user_code", user_code)
        live = [i for i in items if i["expires_at"] >= time.time() and i["status"] == "pending"]
        return live[0] if live else None

    def confirm_pairing(self, device_hash: str, owner_id: str, name: str) -> None:
        try:
            self.db.update_item(
                TableName=self.t["pairings"],
                Key=_item(device_hash=device_hash),
                UpdateExpression="SET #s = :c, owner_id = :o, connector_name = :n",
                ConditionExpression="#s = :p AND expires_at >= :now",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=_vals(c="confirmed", o=owner_id, n=name, p="pending", now=int(time.time())),
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise Conflict("código expirado ou já usado") from exc
            raise

    def deliver_pairing(self, device_hash: str, connector: Connector, key_hash: str) -> None:
        """Marca o pareamento como entregue e cria o conector, atomicamente."""
        self._transact(
            [
                {
                    "Update": {
                        "TableName": self.t["pairings"],
                        "Key": _item(device_hash=device_hash),
                        "UpdateExpression": "SET #s = :d, connector_id = :cid",
                        "ConditionExpression": "#s = :c",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": _vals(d="delivered", c="confirmed", cid=connector.connector_id),
                    }
                },
                {
                    "Put": {
                        "TableName": self.t["connectors"],
                        "Item": _item(
                            connector_id=connector.connector_id,
                            owner_id=connector.owner_id,
                            key_hash=key_hash,
                            doc=connector.model_dump_json(),
                        ),
                        "ConditionExpression": "attribute_not_exists(connector_id)",
                    }
                },
            ],
            reasons={0: Conflict("este pareamento já foi entregue")},
        )

    # ---- conectores --------------------------------------------------------

    def get_connector(self, connector_id: str) -> Connector:
        item = self._get("connectors", connector_id=connector_id)
        if item is None:
            raise NotFound(f"conector {connector_id} não encontrado")
        return Connector.model_validate_json(item["doc"])

    def get_connector_key_hash(self, connector_id: str) -> str | None:
        item = self._get("connectors", connector_id=connector_id)
        return item["key_hash"] if item else None

    def save_connector(self, connector: Connector) -> None:
        self.db.update_item(
            TableName=self.t["connectors"],
            Key=_item(connector_id=connector.connector_id),
            UpdateExpression="SET #d = :d",
            ConditionExpression="attribute_exists(connector_id)",
            ExpressionAttributeNames={"#d": "doc"},
            ExpressionAttributeValues=_vals(d=connector.model_dump_json()),
        )

    def connectors_for_owner(self, owner_id: str) -> list[Connector]:
        items = self._query("connectors", "owner-index", "owner_id", owner_id)
        return sorted((Connector.model_validate_json(i["doc"]) for i in items), key=lambda c: c.created_at)

    def delete_connector(self, connector_id: str) -> None:
        self.db.delete_item(TableName=self.t["connectors"], Key=_item(connector_id=connector_id))

    # ---- impressoras -------------------------------------------------------

    def create_printer(self, printer: Printer) -> None:
        self.db.put_item(
            TableName=self.t["printers"],
            Item=self._printer_item(printer) | _item(booking_version=0),
            ConditionExpression="attribute_not_exists(printer_id)",
        )

    def _printer_item(self, printer: Printer) -> dict:
        return _item(
            printer_id=printer.printer_id,
            connector_id=printer.connector_id,
            owner_id=printer.owner_id,
            published="1" if printer.published else None,
            doc=printer.model_dump_json(exclude=OUTSIDE_DOC),
        )

    def save_printer(self, printer: Printer) -> None:
        """Atualiza o documento preservando booking_version."""
        names = {"#d": "doc"}
        values = _vals(d=printer.model_dump_json(exclude=OUTSIDE_DOC))
        if printer.published:
            expression = "SET #d = :d, published = :p"
            values |= _vals(p="1")
        else:
            expression = "SET #d = :d REMOVE published"
        self.db.update_item(
            TableName=self.t["printers"],
            Key=_item(printer_id=printer.printer_id),
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(printer_id)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )

    def get_printer(self, printer_id: str) -> tuple[Printer, int]:
        """Devolve a impressora e a versão de reservas (para controle de concorrência)."""
        item = self._get("printers", printer_id=printer_id)
        if item is None:
            raise NotFound(f"impressora {printer_id} não encontrada")
        return _printer_from(item), int(item.get("booking_version", 0))

    def update_printer_status(self, printer_id: str, status: MachineStatus, seen: datetime) -> None:
        """Telemetria fica fora do `doc`: o heartbeat não sobrescreve edições do dono."""
        self.db.update_item(
            TableName=self.t["printers"],
            Key=_item(printer_id=printer_id),
            UpdateExpression="SET status_doc = :s, last_seen = :t",
            ConditionExpression="attribute_exists(printer_id)",
            ExpressionAttributeValues=_vals(s=status.model_dump_json(), t=seen.isoformat()),
        )

    def save_timing(self, printer_id: str, timing: PrintTiming) -> None:
        """Histórico de tempo (estimado x real), gravado a cada recibo concluído."""
        self.db.update_item(
            TableName=self.t["printers"],
            Key=_item(printer_id=printer_id),
            UpdateExpression="SET timing_doc = :t",
            ConditionExpression="attribute_exists(printer_id)",
            ExpressionAttributeValues=_vals(t=timing.model_dump_json()),
        )

    def printers_for_connector(self, connector_id: str) -> list[Printer]:
        items = self._query("printers", "connector-index", "connector_id", connector_id)
        return sorted((_printer_from(i) for i in items), key=lambda p: p.created_at)

    def printers_for_owner(self, owner_id: str) -> list[Printer]:
        items = self._query("printers", "owner-index", "owner_id", owner_id)
        return sorted((_printer_from(i) for i in items), key=lambda p: p.created_at)

    def published_printers(self) -> list[Printer]:
        kwargs: dict[str, Any] = {"TableName": self.t["printers"], "IndexName": "published-index"}
        items: list[dict] = []
        while True:  # índice esparso: só impressoras publicadas têm o atributo
            page = self.db.scan(**kwargs)
            items += [_plain(i) for i in page.get("Items", [])]
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return [_printer_from(i) for i in items]

    def delete_printer(self, printer_id: str) -> None:
        self.db.delete_item(TableName=self.t["printers"], Key=_item(printer_id=printer_id))

    # ---- reservas ----------------------------------------------------------

    def _reservation_item(self, r: Reservation) -> dict:
        return _item(
            reservation_id=r.reservation_id,
            printer_id=r.printer_id,
            connector_id=r.connector_id,
            consumer_id=r.consumer_id,
            provider_id=r.provider_id,
            start=r.start.isoformat(),
            state=r.state.value,
            doc=r.model_dump_json(),
        )

    def get_reservation(self, reservation_id: str) -> Reservation:
        item = self._get("reservations", reservation_id=reservation_id)
        if item is None:
            raise NotFound(f"reserva {reservation_id} não encontrada")
        return Reservation.model_validate_json(item["doc"])

    def reservations_for_printer(self, printer_id: str) -> list[Reservation]:
        items = self._query("reservations", "printer-index", "printer_id", printer_id)
        return [Reservation.model_validate_json(i["doc"]) for i in items]

    def reservations_for_consumer(self, consumer_id: str) -> list[Reservation]:
        items = self._query("reservations", "consumer-index", "consumer_id", consumer_id, forward=False)
        return [Reservation.model_validate_json(i["doc"]) for i in items]

    def reservations_for_connector(self, connector_id: str) -> list[Reservation]:
        items = self._query("reservations", "connector-index", "connector_id", connector_id)
        return [Reservation.model_validate_json(i["doc"]) for i in items]

    def create_chat_message(self, message: ReservationChatMessage) -> None:
        self.db.put_item(
            TableName=self.t["chat_messages"],
            Item=_item(
                reservation_id=message.reservation_id,
                message_id=message.message_id,
                doc=message.model_dump_json(),
            ),
            ConditionExpression="attribute_not_exists(reservation_id) AND attribute_not_exists(message_id)",
        )

    def chat_messages(self, reservation_id: str, limit: int = 100) -> list[ReservationChatMessage]:
        items = self._query(
            "chat_messages", None, "reservation_id", reservation_id, forward=False, Limit=limit
        )
        return [ReservationChatMessage.model_validate_json(item["doc"]) for item in reversed(items)]

    def _reservation_put(self, r: Reservation, expected: Iterable[ReservationState] | None) -> dict:
        put: dict[str, Any] = {"TableName": self.t["reservations"], "Item": self._reservation_item(r)}
        if expected is None:
            put["ConditionExpression"] = "attribute_not_exists(reservation_id)"
        else:
            states = sorted(s.value for s in expected)
            put["ConditionExpression"] = f"#s IN ({', '.join(f':s{i}' for i in range(len(states)))})"
            put["ExpressionAttributeNames"] = {"#s": "state"}
            put["ExpressionAttributeValues"] = {f":s{i}": _ser.serialize(s) for i, s in enumerate(states)}
        return {"Put": put}

    def save_reservation(self, r: Reservation, expected: Iterable[ReservationState]) -> None:
        """Grava só se o estado atual estiver em `expected` (sem mexer em créditos)."""
        self._transact([self._reservation_put(r, expected)], reasons={0: Conflict("a reserva mudou de estado")})

    def book(self, r: Reservation, printer_version: int) -> None:
        """Cria a reserva e bloqueia os créditos do consumidor."""
        self._transact(
            [
                self._reservation_put(r, None),
                {
                    "Update": {
                        "TableName": self.t["printers"],
                        "Key": _item(printer_id=r.printer_id),
                        "UpdateExpression": "SET booking_version = :next",
                        "ConditionExpression": "booking_version = :v",
                        "ExpressionAttributeValues": _vals(v=printer_version, next=printer_version + 1),
                    }
                },
                self._wallet_update(r.consumer_id, balance=-r.cost, held=+r.cost, require_balance=r.cost),
                self._ledger_put(r.consumer_id, -r.cost, "hold", r.reservation_id),
            ],
            reasons={
                1: Conflict("outra reserva foi feita nesta impressora agora; confira os horários e tente de novo"),
                2: InsufficientCredits(f"saldo insuficiente: a reserva custa {r.cost} créditos"),
            },
        )

    def settle(self, r: Reservation, expected: Iterable[ReservationState], pay_provider: bool) -> None:
        """Fecha a reserva: paga o fornecedor ou devolve ao consumidor."""
        items = [self._reservation_put(r, expected)]
        if pay_provider and r.consumer_id == r.provider_id:
            # reservou a própria máquina: uma transação não pode mexer duas vezes na mesma carteira
            items += [
                self._wallet_update(r.provider_id, balance=+r.cost, held=-r.cost),
                self._ledger_put(r.provider_id, r.cost, "earn", r.reservation_id),
            ]
        elif pay_provider:
            items += [
                self._wallet_update(r.consumer_id, balance=0, held=-r.cost),
                self._wallet_update(r.provider_id, balance=+r.cost, held=0),
                self._ledger_put(r.provider_id, r.cost, "earn", r.reservation_id),
            ]
        else:
            items += [
                self._wallet_update(r.consumer_id, balance=+r.cost, held=-r.cost),
                self._ledger_put(r.consumer_id, r.cost, "refund", r.reservation_id),
            ]
        self._transact(items, reasons={0: Conflict("a reserva mudou de estado")})

    # ---- carteira ----------------------------------------------------------

    def _wallet_update(self, user_id: str, *, balance: int, held: int, require_balance: int | None = None) -> dict:
        update: dict[str, Any] = {
            "TableName": self.t["wallets"],
            "Key": _item(user_id=user_id),
            "UpdateExpression": "SET balance = if_not_exists(balance, :z) + :b, held = if_not_exists(held, :z) + :h",
            "ExpressionAttributeValues": _vals(z=0, b=balance, h=held),
        }
        if require_balance is not None:
            update["ConditionExpression"] = "balance >= :need"
            update["ExpressionAttributeValues"] |= _vals(need=require_balance)
        return {"Update": update}

    def _ledger_put(self, user_id: str, amount: int, kind: str, reference: str) -> dict:
        entry = LedgerEntry(
            entry_id=f"{_now_iso()}#{uuid.uuid4().hex[:8]}",
            user_id=user_id,
            amount=amount,
            kind=kind,
            reference=reference,
            created_at=datetime.now().astimezone(),
        )
        return {
            "Put": {
                "TableName": self.t["ledger"],
                "Item": _item(user_id=user_id, entry_id=entry.entry_id, doc=entry.model_dump_json()),
            }
        }

    def purchase(self, user_id: str, credits: int, reference: str) -> None:
        self._transact(
            [
                self._wallet_update(user_id, balance=credits, held=0),
                self._ledger_put(user_id, credits, "purchase", reference),
            ]
        )

    def get_wallet(self, user_id: str) -> Wallet:
        item = self._get("wallets", user_id=user_id)
        if item is None:
            return Wallet(user_id=user_id)
        return Wallet(user_id=user_id, balance=int(item.get("balance", 0)), held=int(item.get("held", 0)))

    # ---- empresa e ERP (no item da carteira, fora do saldo) ------------------

    def get_company(self, user_id: str) -> Company:
        item = self._get("wallets", user_id=user_id)
        if not item or "company_doc" not in item:
            return Company()
        return Company.model_validate_json(item["company_doc"])

    def save_company(self, user_id: str, company: Company) -> None:
        self.db.update_item(
            TableName=self.t["wallets"],
            Key=_item(user_id=user_id),
            UpdateExpression="SET company_doc = :c",
            ExpressionAttributeValues=_vals(c=company.model_dump_json()),
        )

    def save_erp_key(self, user_id: str, company: Company, key_hash: str) -> None:
        self.db.update_item(
            TableName=self.t["wallets"],
            Key=_item(user_id=user_id),
            UpdateExpression="SET company_doc = :c, erp_key_hash = :h",
            ExpressionAttributeValues=_vals(c=company.model_dump_json(), h=key_hash),
        )

    def get_erp_key_hash(self, user_id: str) -> str | None:
        item = self._get("wallets", user_id=user_id)
        return item.get("erp_key_hash") if item else None

    def reservations_for_provider(self, provider_id: str) -> list[Reservation]:
        result = [r for p in self.printers_for_owner(provider_id) for r in self.reservations_for_printer(p.printer_id)]
        return sorted(result, key=lambda r: r.start, reverse=True)

    def ledger(self, user_id: str, limit: int = 50) -> list[LedgerEntry]:
        items = self._query("ledger", None, "user_id", user_id, forward=False, Limit=limit)
        return [LedgerEntry.model_validate_json(i["doc"]) for i in items[:limit]]

    # ---- arquivos ----------------------------------------------------------

    @staticmethod
    def gcode_key(r: Reservation) -> str:
        return f"reservations/{r.reservation_id}/{r.file_name}"

    @staticmethod
    def upload_key(user_id: str, upload_id: str) -> str:
        """Arquivo enviado antes de reservar (expira em 1 dia pela regra do bucket)."""
        return f"uploads/{user_id}/{upload_id}"

    def _put_url(self, key: str) -> str:
        return self.s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=self.settings.upload_url_ttl_s,
        )

    def upload_url(self, r: Reservation) -> str:
        return self._put_url(self.gcode_key(r))

    def pre_upload_url(self, user_id: str, upload_id: str) -> str:
        return self._put_url(self.upload_key(user_id, upload_id))

    @staticmethod
    def printer_photo_key(printer_id: str) -> str:
        return f"printer-photos/{printer_id}/image"

    def save_printer_photo(self, printer_id: str, content: bytes, content_type: str) -> str:
        key = self.printer_photo_key(printer_id)
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            CacheControl="no-cache",
        )
        return key

    def printer_photo_url(self, key: str) -> str:
        return self.s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=self.settings.download_url_ttl_s,
        )

    def delete_printer_photo(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def copy_to_reservation(self, source_key: str, r: Reservation) -> None:
        """O arquivo conferido vira o da reserva (cópia dentro do bucket: a URL de
        envio original não consegue mais trocá-lo)."""
        self.s3.copy_object(
            Bucket=self.bucket, Key=self.gcode_key(r), CopySource={"Bucket": self.bucket, "Key": source_key}
        )

    def download_url(self, r: Reservation) -> str:
        return self.s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": self.gcode_key(r)},
            ExpiresIn=self.settings.download_url_ttl_s,
        )

    def hash_upload(self, r: Reservation, consume: Callable[[bytes], None] | None = None) -> tuple[int, str]:
        """Tamanho e sha256 do arquivo enviado; `consume` recebe cada pedaço lido."""
        return self.hash_object(self.gcode_key(r), consume)

    def hash_object(self, key: str, consume: Callable[[bytes], None] | None = None) -> tuple[int, str]:
        try:
            head = self.s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            raise NotFound("o arquivo ainda não foi enviado para a URL de upload") from exc
        size = head["ContentLength"]
        if size > self.settings.max_gcode_bytes:
            raise Conflict(f"arquivo maior que {self.settings.max_gcode_bytes // 1_048_576} MB")
        body = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"]
        digest = hashlib.sha256()
        for chunk in iter(lambda: body.read(1 << 20), b""):
            digest.update(chunk)
            if consume is not None:
                consume(chunk)
        return size, digest.hexdigest()


# ---- esquema (testes e desenvolvimento local; produção = Terraform) ---------


def _gsi(name: str, hash_key: str, range_key: str | None = None) -> dict:
    schema = [{"AttributeName": hash_key, "KeyType": "HASH"}]
    if range_key:
        schema.append({"AttributeName": range_key, "KeyType": "RANGE"})
    return {"IndexName": name, "KeySchema": schema, "Projection": {"ProjectionType": "ALL"}}


def _schema(hash_key: str, range_key: str | None = None, attrs: tuple[str, ...] = (), gsis: tuple = ()) -> dict:
    keys = [{"AttributeName": hash_key, "KeyType": "HASH"}]
    if range_key:
        keys.append({"AttributeName": range_key, "KeyType": "RANGE"})
    names = dict.fromkeys([hash_key, *([range_key] if range_key else []), *attrs])
    schema: dict[str, Any] = {
        "KeySchema": keys,
        "AttributeDefinitions": [{"AttributeName": n, "AttributeType": "S"} for n in names],
    }
    if gsis:
        schema["GlobalSecondaryIndexes"] = list(gsis)
    return schema


TABLE_SCHEMAS = {
    "pairings": _schema("device_hash", attrs=("user_code",), gsis=(_gsi("user-code-index", "user_code"),)),
    "connectors": _schema("connector_id", attrs=("owner_id",), gsis=(_gsi("owner-index", "owner_id"),)),
    "printers": _schema(
        "printer_id",
        attrs=("connector_id", "owner_id", "published"),
        gsis=(
            _gsi("connector-index", "connector_id"),
            _gsi("owner-index", "owner_id"),
            _gsi("published-index", "published"),
        ),
    ),
    "reservations": _schema(
        "reservation_id",
        attrs=("printer_id", "consumer_id", "connector_id", "start"),
        gsis=(
            _gsi("printer-index", "printer_id", "start"),
            _gsi("consumer-index", "consumer_id", "start"),
            _gsi("connector-index", "connector_id", "start"),
        ),
    ),
    "chat_messages": _schema("reservation_id", "message_id"),
    "wallets": _schema("user_id"),
    "ledger": _schema("user_id", "entry_id"),
}


def create_resources(settings: Settings, session: Any = None) -> None:
    session = session or boto3.session.Session()
    local = settings.aws_endpoint_url or None
    dynamodb = session.client("dynamodb", endpoint_url=local)
    for name, schema in TABLE_SCHEMAS.items():
        dynamodb.create_table(TableName=settings.table(name), BillingMode="PAY_PER_REQUEST", **schema)
    region = session.region_name or "us-east-1"
    kwargs = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
    s3 = session.client("s3", endpoint_url=local)
    s3.create_bucket(Bucket=settings.gcode_bucket, **kwargs)
    if local:  # no S3 de verdade o CORS vem do Terraform
        s3.put_bucket_cors(
            Bucket=settings.gcode_bucket,
            CORSConfiguration={
                "CORSRules": [{"AllowedMethods": ["PUT", "GET"], "AllowedOrigins": list(settings.cors_origins), "AllowedHeaders": ["*"]}]
            },
        )
