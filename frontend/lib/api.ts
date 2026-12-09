"use client";

import { useAuth } from "@clerk/react";
import { useCallback, useEffect, useState } from "react";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");

// ---- tipos (espelham backend/src/icn_backend/models.py) -----------------------

export type MachineKind = "printer_3d" | "cnc";
export type MachineState = "offline" | "idle" | "working" | "paused" | "error";
export type ReservationState = "booked" | "ready" | "dispatched" | "running" | "awaiting_invoice" | "completed" | "cancelled" | "failed";

export interface Region { city: string; state: string }
export interface BuildVolume { x_mm: number; y_mm: number; z_mm: number }
export interface Window { weekday: number; start: string; end: string }
export interface Temperature { actual: number | null; target: number | null }
export interface MachineStatus {
  state: MachineState;
  state_text: string;
  temperatures: Record<string, Temperature>;
  job: { file_name: string | null; progress: number; elapsed_s: number | null; remaining_s: number | null } | null;
}

/** Modelo do catálogo (GET /printer-models), gerado dos perfis do OrcaSlicer. */
export interface PrinterModelSpec {
  model_id: string;
  vendor: string;
  name: string;
  build_volume: BuildVolume;
  bed: { shape: "rect" | "round"; x_min: number; y_min: number; x_max: number; y_max: number };
  nozzles_mm: number[];
  max_speed_mm_s: number | null;
  max_accel_mm_s2: number | null;
  gcode_flavor: string | null;
  materials: string[];
}

export interface PublicPrinter {
  printer_id: string;
  photo_url: string | null;
  issues_invoice: boolean;
  name: string;
  kind: MachineKind;
  model: string;
  build_volume: BuildVolume | null;
  materials: string[];
  nozzle_mm: number | null;
  description: string;
  price_per_hour: number;
  region: Region;
  availability: Window[];
  online: boolean;
  state: MachineState | null;
}

/** O que a própria máquina informou ao conector (Klipper, OctoPrint…). */
export interface MachineInfo {
  model: string | null;
  limits: {
    kind: "travel" | "printable";
    x_min: number; x_max: number; y_min: number; y_max: number; z_min: number; z_max: number;
    round_bed: boolean;
    max_velocity_mm_s: number | null;
    max_accel_mm_s2: number | null;
  } | null;
  nozzle_mm: number | null;
  firmware: string | null;
  source: string;
  read_at: string;
}

export interface TimingSample { reservation_id: string; source: "fatiador" | "calculado"; slicer: string | null; estimated_s: number; actual_s: number; at: string }

export interface Printer {
  printer_id: string;
  connector_id: string;
  local_id: string;
  name: string;
  kind: MachineKind;
  adapter: string;
  model: string;
  model_id: string | null;
  photo_key: string | null;
  photo_url: string | null;
  build_volume: BuildVolume | null;
  materials: string[];
  nozzle_mm: number | null;
  machine: MachineInfo | null;
  timing: { samples: TimingSample[] } | null;
  description: string;
  price_per_hour: number | null;
  region: Region | null;
  availability: Window[];
  published: boolean;
  status: MachineStatus | null;
  last_seen: string | null;
}

export interface Connector { connector_id: string; name: string; created_at: string; last_seen: string | null; version: string | null }
export interface ConnectorView { connector: Connector; online: boolean; printers: Printer[] }

export interface Receipt {
  receipt_id: string;
  machine_id: string;
  file_name: string;
  file_sha256: string;
  started_at: string;
  finished_at: string;
  duration_s: number;
  outcome: "completed" | "cancelled" | "failed";
  final_progress: number;
  telemetry_samples: number;
  telemetry_sha256?: string;
  receipt_sha256: string;
}

export interface GcodeBounds { x_min: number; x_max: number; y_min: number; y_max: number; z_min: number; z_max: number }
export interface GcodeAnalysis {
  binary: boolean;
  slicer: string | null;
  estimated_s: number | null;
  estimate_source: "fatiador" | "calculado" | null;
  adjusted_s: number | null;
  adjust_factor: number | null;
  adjust_samples: number;
  bounds: GcodeBounds | null;
  moves: number;
  max_nozzle_c: number | null;
  max_bed_c: number | null;
  warnings: string[];
}

export interface Reservation {
  reservation_id: string;
  printer_id: string;
  provider_id: string;
  consumer_id: string;
  start: string;
  end: string;
  cost: number;
  state: ReservationState;
  file_name: string;
  file_size: number | null;
  file_sha256: string | null;
  analysis: GcodeAnalysis | null;
  cancel_requested: boolean;
  receipt: Receipt | null;
  receipt_valid: boolean | null;
  receipt_problems: string[];
  requires_invoice: boolean;
  invoice_request: InvoiceRequest | null;
  invoice: Invoice | null;
  created_at: string;
}

export interface ReservationChatMessage {
  reservation_id: string;
  message_id: string;
  sender_id: string;
  sender_role: "consumer" | "provider";
  content: string;
  created_at: string;
}

/** O que a NFS-e precisa ter para ser aceita (cliente com ERP). */
export interface InvoiceRequest {
  provider_cnpj: string | null;
  taker_cnpj: string | null;
  taker_name: string | null;
  amount_brl: string;
  reference: string;
  description: string;
  requested_at: string;
}

/** NFS-e recebida para a reserva, com o resultado da conferência. */
export interface Invoice {
  access_key: string | null;
  number: string | null;
  issued_at: string | null;
  provider_cnpj: string | null;
  taker_cnpj: string | null;
  amount_brl: string | null;
  description: string | null;
  environment: string | null;
  xml_sha256: string;
  accepted: boolean;
  problems: string[];
  signature_checked: boolean;
  received_at: string;
  source: "site" | "erp";
}
export interface InvoiceCheck { accepted: boolean; problems: string[]; reservation: Reservation }

export interface Company {
  cnpj: string | null;
  legal_name: string | null;
  requires_invoice: boolean;
  webhook_url: string | null;
  webhook_secret: string | null;
  erp_key_created_at: string | null;
}
export interface CompanyView { company: Company; has_erp_key: boolean }
export interface ErpKey { erp_key: string; created_at: string }
export interface Delivery { event: string; url: string; delivered: boolean; status_code: number | null; error: string | null }

export interface ReservationCreated { reservation: Reservation; upload_url: string | null; upload_expires_in_s: number | null }
export interface UploadCreated { upload_id: string; upload_url: string; upload_expires_in_s: number }
/** POST /uploads/{id}/check: o arquivo conferido contra a impressora, antes do horário. */
export interface UploadCheck {
  file_size: number;
  file_sha256: string;
  analysis: GcodeAnalysis;
  problems: string[];
  needed_s: number | null;
  suggested_slots: number | null;
}
export interface Slot { start: string; end: string }
export interface Wallet { user_id: string; balance: number; held: number }
export interface LedgerEntry { entry_id: string; amount: number; kind: string; reference: string; created_at: string }
export interface WalletView { wallet: Wallet; entries: LedgerEntry[] }
export interface ReceiptCheck { reservation_id: string; printer_id: string; valid: boolean; problems: string[]; receipt: Receipt }

// ---- chamadas -----------------------------------------------------------------

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}, token?: string | null): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (typeof init.body === "string" && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Não foi possível falar com a plataforma. Verifique a conexão.");
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) ? body.detail.map((d: { msg: string }) => d.msg).join("; ") : `erro ${response.status}`;
    throw new ApiError(response.status, detail);
  }
  return body as T;
}

/** Cliente da API com o token do Clerk (quando há sessão). */
export function useApi() {
  const { getToken } = useAuth();
  return useCallback(
    async <T,>(path: string, init: RequestInit = {}): Promise<T> => request<T>(path, init, await getToken()),
    [getToken],
  );
}

/** Como useApi, mas devolve o corpo como texto (ex.: XML). */
export function useApiText() {
  const { getToken } = useAuth();
  return useCallback(
    async (path: string): Promise<string> => {
      const token = await getToken();
      const response = await fetch(`${API_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new ApiError(response.status, typeof body.detail === "string" ? body.detail : `erro ${response.status}`);
      }
      return response.text();
    },
    [getToken],
  );
}

/** Carrega um recurso e recarrega quando `deps` mudam. `refresh()` busca de novo. */
export function useResource<T>(path: string | null, intervalMs = 0) {
  const api = useApi();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!path) return;
    let active = true;
    api<T>(path)
      .then((value) => active && (setData(value), setError(null)))
      .catch((err: Error) => active && setError(err.message))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [api, path, tick]);

  useEffect(() => {
    if (!intervalMs) return;
    const id = setInterval(() => setTick((t) => t + 1), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);

  return { data, error, loading, refresh: () => setTick((t) => t + 1) };
}

/** Envia o G-code direto para o S3 pela URL pré-assinada. */
export async function uploadToUrl(url: string, file: File): Promise<void> {
  const response = await fetch(url, { method: "PUT", body: file });
  if (!response.ok) throw new ApiError(response.status, `falha no envio do arquivo (HTTP ${response.status})`);
}

/** Copiloto de engenharia: o que a plataforma entendeu do pedido e as máquinas que servem. */
export interface CopilotNeed {
  x_mm: number | null;
  y_mm: number | null;
  z_mm: number | null;
  material: string | null;
  city: string | null;
  state: string | null;
  quantity: number | null;
  deadline: string | null;
}
export interface CopilotMatch { printer: PublicPrinter; url: string; reasons: string[]; warnings: string[]; next_slot: Slot | null }
export interface CopilotAnswer {
  need: CopilotNeed;
  understood_by: "ia" | "regras";
  message: string;
  matches: CopilotMatch[];
  excluded: string[];
}
