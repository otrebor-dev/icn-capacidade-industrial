"""Modelos da plataforma.

Conta (Clerk) ─┬─ fornecedor: Conector ──< Impressora (agenda, preço, região)
               └─ consumidor: Reserva (horário + G-code + recibo) e Carteira de créditos
"""

from datetime import datetime
from enum import StrEnum
from statistics import median
from typing import Literal

from icn_connector.models import MachineInfo, MachineKind, MachineLimits, MachineStatus
from icn_connector.proof import Receipt
from pydantic import BaseModel, Field, field_validator

# ---- fornecedor ------------------------------------------------------------


class Connector(BaseModel):
    connector_id: str
    owner_id: str
    name: str
    created_at: datetime
    last_seen: datetime | None = None
    version: str | None = None


class BuildVolume(BaseModel):
    x_mm: int = Field(gt=0, le=5000)
    y_mm: int = Field(gt=0, le=5000)
    z_mm: int = Field(gt=0, le=5000)

    @classmethod
    def from_limits(cls, limits: MachineLimits) -> "BuildVolume | None":
        """Volume a partir do que a máquina informou como área imprimível."""
        if limits.kind != "printable":
            return None  # limite de movimento passa da mesa: não serve de volume
        size = (limits.x_max - limits.x_min, limits.y_max - limits.y_min, limits.z_max - limits.z_min)
        if not all(0 < v <= 5000 for v in size):
            return None
        x, y, z = (round(v) for v in size)
        return cls(x_mm=x, y_mm=y, z_mm=z)


class Region(BaseModel):
    city: str = Field(min_length=2, max_length=80)
    state: str = Field(min_length=2, max_length=2, description="UF, ex.: SP")

    @field_validator("state")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.upper()


class Window(BaseModel):
    """Janela semanal de disponibilidade, no fuso America/Sao_Paulo."""

    weekday: int = Field(ge=0, le=6, description="0 = segunda ... 6 = domingo")
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[03]0$", description="HH:MM, múltiplo de 30 min")
    end: str = Field(pattern=r"^(([01]\d|2[0-3]):[03]0|24:00)$")

    @field_validator("end")
    @classmethod
    def after_start(cls, value: str, info) -> str:
        start = info.data.get("start")
        if start and value <= start:
            raise ValueError("fim deve ser depois do início")
        return value


EstimateSource = Literal["fatiador", "calculado"]
TIMING_MIN_SAMPLES = 3  # impressões concluídas antes de corrigir a estimativa


class TimingSample(BaseModel):
    """Uma impressão concluída: estimado x real (ver icn_backend.timing)."""

    reservation_id: str
    source: EstimateSource
    slicer: str | None = None
    estimated_s: int
    actual_s: int
    at: datetime

    @property
    def ratio(self) -> float:
        return self.actual_s / self.estimated_s


class PrintTiming(BaseModel):
    samples: list[TimingSample] = Field(default_factory=list)

    def for_source(self, source: EstimateSource) -> list[TimingSample]:
        return [s for s in self.samples if s.source == source]

    def factor(self, source: EstimateSource) -> float | None:
        ratios = [s.ratio for s in self.for_source(source)]
        if len(ratios) < TIMING_MIN_SAMPLES:
            return None
        return round(median(ratios), 3)

    def summary(self) -> dict[str, dict]:
        """Para a tela do fornecedor: amostras e fator por fonte."""
        return {
            source: {"samples": len(self.for_source(source)), "factor": self.factor(source)}
            for source in ("fatiador", "calculado")
            if self.for_source(source)
        }


class Printer(BaseModel):
    printer_id: str
    connector_id: str
    owner_id: str
    local_id: str = Field(description="identificador da impressora dentro do conector")
    name: str
    kind: MachineKind
    adapter: str
    # detalhes que o dono completa (o conector preenche o que conseguir)
    model: str = ""
    model_id: str | None = Field(None, description="modelo no catálogo (GET /printer-models)")
    photo_key: str | None = None
    build_volume: BuildVolume | None = None
    materials: list[str] = Field(default_factory=list)
    nozzle_mm: float | None = None
    machine: MachineInfo | None = Field(None, description="lido da máquina pelo conector; atualizado a cada registro")
    description: str = ""
    price_per_hour: int | None = Field(None, description="créditos por hora")
    region: Region | None = None
    availability: list[Window] = Field(default_factory=list)
    published: bool = False
    # histórico de tempo (fora do doc, como a telemetria: só os recibos gravam)
    timing: PrintTiming | None = None
    # telemetria
    status: MachineStatus | None = None
    last_seen: datetime | None = None
    created_at: datetime


class PrinterUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    model: str | None = Field(None, max_length=80)
    model_id: str | None = Field(None, max_length=80)
    build_volume: BuildVolume | None = None
    materials: list[str] | None = Field(None, max_length=20)
    nozzle_mm: float | None = Field(None, gt=0, le=5)
    description: str | None = Field(None, max_length=1000)
    price_per_hour: int | None = Field(None, ge=1, le=100_000)
    region: Region | None = None
    availability: list[Window] | None = Field(None, max_length=50)
    published: bool | None = None


class PublicPrinter(BaseModel):
    """O que o consumidor vê na vitrine."""

    printer_id: str
    photo_url: str | None = None
    name: str
    kind: MachineKind
    model: str
    build_volume: BuildVolume | None
    materials: list[str]
    nozzle_mm: float | None
    description: str
    price_per_hour: int
    region: Region
    availability: list[Window]
    online: bool
    state: str | None
    issues_invoice: bool = Field(False, description="o fornecedor cadastrou CNPJ: pode emitir NFS-e")


# ---- reservas --------------------------------------------------------------


class ReservationState(StrEnum):
    BOOKED = "booked"  # horário reservado, esperando o G-code
    READY = "ready"  # G-code conferido, esperando o horário
    DISPATCHED = "dispatched"  # conector baixou o arquivo
    RUNNING = "running"
    AWAITING_INVOICE = "awaiting_invoice"  # recibo válido, cliente com ERP: créditos esperam a NFS-e
    COMPLETED = "completed"  # recibo válido (e NFS-e, se exigida): créditos foram para o fornecedor
    CANCELLED = "cancelled"  # créditos devolvidos
    FAILED = "failed"  # falha ou recibo inválido: créditos devolvidos


OPEN_STATES = {
    ReservationState.BOOKED,
    ReservationState.READY,
    ReservationState.DISPATCHED,
    ReservationState.RUNNING,
    ReservationState.AWAITING_INVOICE,
}
AT_MACHINE = {ReservationState.DISPATCHED, ReservationState.RUNNING}


class GcodeBounds(BaseModel):
    """Limites (mm) dos movimentos que extrudam."""

    x_min: float
    x_max: float
    y_min: float
    y_max: float
    z_min: float
    z_max: float


class GcodeAnalysis(BaseModel):
    """O que a plataforma leu do G-code no envio."""

    binary: bool = False
    slicer: str | None = None
    estimated_s: int | None = Field(None, description="tempo estimado de impressão")
    estimate_source: EstimateSource | None = None
    adjusted_s: int | None = Field(None, description="estimativa corrigida pelo histórico desta impressora")
    adjust_factor: float | None = None
    adjust_samples: int = 0
    bounds: GcodeBounds | None = None
    moves: int = 0
    max_nozzle_c: int | None = None
    max_bed_c: int | None = None
    warnings: list[str] = Field(default_factory=list)


class Reservation(BaseModel):
    reservation_id: str
    printer_id: str
    connector_id: str
    provider_id: str
    consumer_id: str
    start: datetime
    end: datetime
    cost: int = Field(description="créditos bloqueados na reserva")
    state: ReservationState
    file_name: str
    file_size: int | None = None
    file_sha256: str | None = None
    analysis: GcodeAnalysis | None = None
    cancel_requested: bool = False
    receipt: Receipt | None = None
    receipt_valid: bool | None = None
    receipt_problems: list[str] = Field(default_factory=list)
    requires_invoice: bool = Field(False, description="cliente com ERP: o pagamento só sai com a NFS-e do fornecedor")
    invoice_request: "InvoiceRequest | None" = None
    invoice: "Invoice | None" = None
    created_at: datetime
    updated_at: datetime


class ReservationCreate(BaseModel):
    printer_id: str
    start: datetime
    end: datetime
    file_name: str = Field(min_length=1, max_length=200, pattern=r"^[^/\\]+$")
    upload_id: str | None = Field(
        None, pattern=r"^[0-9a-f]{32}$", description="arquivo já enviado (POST /uploads): a reserva nasce pronta"
    )


class ReservationCreated(BaseModel):
    reservation: Reservation
    upload_url: str | None = Field(None, description="só quando a reserva foi criada sem arquivo")
    upload_expires_in_s: int | None = None


class ReservationChatMessage(BaseModel):
    reservation_id: str
    message_id: str
    sender_id: str
    sender_role: Literal["consumer", "provider"]
    content: str = Field(min_length=1, max_length=2000)
    created_at: datetime


class ReservationChatMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("a mensagem não pode estar vazia")
        return value


# ---- envio antes de reservar -------------------------------------------------


class UploadCreated(BaseModel):
    upload_id: str
    upload_url: str
    upload_expires_in_s: int


class UploadCheckRequest(BaseModel):
    printer_id: str


class UploadCheck(BaseModel):
    """O arquivo conferido contra a impressora, antes de escolher o horário."""

    file_size: int
    file_sha256: str
    analysis: GcodeAnalysis
    problems: list[str] = Field(description="impedem a reserva nesta impressora")
    needed_s: int | None = Field(None, description="tempo a reservar (estimativa, já corrigida pelo histórico)")
    suggested_slots: int | None = Field(None, description="blocos de 30 min sugeridos, com folga de 10%")


class Slot(BaseModel):
    start: datetime
    end: datetime


# ---- carteira --------------------------------------------------------------


class Wallet(BaseModel):
    user_id: str
    balance: int = 0
    held: int = Field(0, description="créditos bloqueados em reservas abertas")


class LedgerEntry(BaseModel):
    entry_id: str
    user_id: str
    amount: int
    kind: str  # purchase | hold | refund | release | earn
    reference: str
    created_at: datetime


class Purchase(BaseModel):
    credits: int = Field(gt=0, le=10_000)


# ---- pareamento do conector --------------------------------------------------


class PairStart(BaseModel):
    device_code: str = Field(description="segredo do conector; só ele conhece")
    user_code: str = Field(description="código curto que a pessoa digita no site")
    verification_url: str
    expires_in: int
    interval: int


class PairConfirm(BaseModel):
    user_code: str = Field(min_length=6, max_length=12)
    name: str = Field("Meu conector", min_length=1, max_length=80)


class PairPoll(BaseModel):
    device_code: str


class PairResult(BaseModel):
    connector_id: str
    connector_key: str = Field(description="entregue uma única vez")
    owner_id: str


# ---- API do conector ------------------------------------------------------------


class AgentPrinter(BaseModel):
    local_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    name: str = Field(min_length=1, max_length=80)
    kind: MachineKind = MachineKind.PRINTER_3D
    adapter: str = Field(max_length=32)
    model: str = ""
    build_volume: BuildVolume | None = None
    nozzle_mm: float | None = None
    machine: MachineInfo | None = Field(None, description="o que a máquina informou (adapter.info())")


class AgentPrinterStatus(BaseModel):
    local_id: str
    status: MachineStatus


class Heartbeat(BaseModel):
    version: str | None = None
    printers: list[AgentPrinterStatus] = Field(default_factory=list, max_length=50)


class HeartbeatReply(BaseModel):
    cancel_reservation_ids: list[str] = Field(default_factory=list)


class AgentJob(BaseModel):
    reservation_id: str
    printer_id: str
    printer_local_id: str
    file_name: str
    file_sha256: str
    download_url: str
    ends_at: datetime


class ReceiptCheck(BaseModel):
    reservation_id: str
    printer_id: str
    valid: bool
    problems: list[str]
    receipt: Receipt


# ---- empresa, ERP e nota fiscal de serviço -----------------------------------


class Company(BaseModel):
    """Dados da empresa da conta (fornecedor ou cliente) e da integração com ERP."""

    cnpj: str | None = Field(None, description="só dígitos")
    legal_name: str | None = None
    requires_invoice: bool = Field(False, description="como cliente: liberar o pagamento só com a NFS-e")
    webhook_url: str | None = None
    webhook_secret: str | None = Field(None, description="assina os webhooks (HMAC-SHA256)")
    erp_key_created_at: datetime | None = None


class CompanyUpdate(BaseModel):
    cnpj: str | None = Field(None, max_length=18)
    legal_name: str | None = Field(None, max_length=150)
    requires_invoice: bool | None = None
    webhook_url: str | None = Field(None, max_length=500)


class ErpKey(BaseModel):
    erp_key: str = Field(description="mostrada uma única vez")
    created_at: datetime


class InvoiceRequest(BaseModel):
    """O que a nota precisa ter para ser aceita (gerado quando o recibo é aprovado)."""

    provider_cnpj: str | None
    taker_cnpj: str | None
    taker_name: str | None
    amount_brl: str = Field(description="valor do serviço, ex.: '20.00'")
    reference: str = Field(description="código que precisa aparecer na descrição do serviço")
    description: str = Field(description="sugestão de descrição do serviço")
    requested_at: datetime


class Invoice(BaseModel):
    """NFS-e recebida para a reserva, com o resultado da conferência."""

    access_key: str | None = Field(None, description="chave de acesso da NFS-e Nacional (50 dígitos)")
    number: str | None = None
    issued_at: str | None = None
    provider_cnpj: str | None = None
    taker_cnpj: str | None = None
    amount_brl: str | None = None
    description: str | None = None
    environment: str | None = Field(None, description="produção ou homologação (tpAmb)")
    xml_sha256: str
    accepted: bool
    problems: list[str] = Field(default_factory=list)
    signature_checked: bool = Field(False, description="na demonstração a assinatura digital não é conferida")
    received_at: datetime
    source: str = Field(description="site ou erp")


class InvoiceSubmit(BaseModel):
    xml: str = Field(min_length=20, max_length=200_000)


class InvoiceCheck(BaseModel):
    accepted: bool
    problems: list[str]
    reservation: Reservation


Reservation.model_rebuild()
