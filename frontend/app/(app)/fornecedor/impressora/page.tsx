"use client";

import { ArrowLeft, Eye } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { RequireAuth } from "@/components/AppShell";
import {
  Button,
  Card,
  CardTitle,
  ErrorBox,
  Field,
  inputClass,
  Loading,
  MachineBadge,
  ReservationBadge,
} from "@/components/ui";
import { InvoicePanel } from "@/components/InvoicePanel";
import { GcodeViewer } from "@/components/GcodeViewer";
import { ReservationChat } from "@/components/ReservationChat";
import { ModelPicker } from "@/components/ModelPicker";
import { useApi, useResource, type Printer, type PrinterModelSpec, type Reservation, type Window } from "@/lib/api";
import { credits, fmtRange, WEEKDAYS } from "@/lib/format";

export default function EditPrinterPage() {
  return (
    <>
      <Link href="/fornecedor" className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-slate-900">
        <ArrowLeft className="h-4 w-4" /> Minhas máquinas
      </Link>
      <RequireAuth reason="Entre para editar suas máquinas.">
        <Suspense fallback={<Loading />}>
          <Content />
        </Suspense>
      </RequireAuth>
    </>
  );
}

function Content() {
  const id = useSearchParams().get("id") ?? "";
  const { data: printers, error, refresh } = useResource<Printer[]>("/printers/mine", 10_000);
  const printer = printers?.find((p) => p.printer_id === id);
  if (error) return <ErrorBox message={error} />;
  if (!printers) return <Loading />;
  if (!printer) return <ErrorBox message="Impressora não encontrada na sua conta." />;
  return (
    <div className="grid gap-6 xl:grid-cols-[1.5fr_1fr]">
      <EditForm key={printer.printer_id} printer={printer} onSaved={refresh} />
      <div className="space-y-6">
        <LiveStatus printer={printer} />
        <Received printerId={printer.printer_id} />
      </div>
    </div>
  );
}

// ---- formulário ---------------------------------------------------------------------

type DayRow = { on: boolean; start: string; end: string };

function toRows(windows: Window[]): DayRow[] {
  return WEEKDAYS.map((_, i) => {
    const w = windows.find((x) => x.weekday === i);
    return w ? { on: true, start: w.start, end: w.end } : { on: false, start: "08:00", end: "18:00" };
  });
}

const HALF_HOURS = Array.from({ length: 49 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, "0")}:${i % 2 ? "30" : "00"}`);

function EditForm({ printer, onSaved }: { printer: Printer; onSaved: () => void }) {
  const api = useApi();
  const [name, setName] = useState(printer.name);
  const [model, setModel] = useState(printer.model);
  const [modelId, setModelId] = useState<string | null>(printer.model_id);
  const [filled, setFilled] = useState(false);
  const [description, setDescription] = useState(printer.description);
  const [materials, setMaterials] = useState(printer.materials.join(", "));
  const [nozzle, setNozzle] = useState(printer.nozzle_mm?.toString() ?? "");
  const [vol, setVol] = useState({
    x: printer.build_volume?.x_mm.toString() ?? "",
    y: printer.build_volume?.y_mm.toString() ?? "",
    z: printer.build_volume?.z_mm.toString() ?? "",
  });
  const [price, setPrice] = useState(printer.price_per_hour?.toString() ?? "");
  const [city, setCity] = useState(printer.region?.city ?? "");
  const [uf, setUf] = useState(printer.region?.state ?? "");
  const [rows, setRows] = useState<DayRow[]>(toRows(printer.availability));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [photoUrl, setPhotoUrl] = useState(printer.photo_url);

  useEffect(() => setSaved(false), [name, model, modelId, description, materials, nozzle, vol, price, city, uf, rows]);

  function body(published: boolean) {
    const volume = vol.x && vol.y && vol.z ? { x_mm: Number(vol.x), y_mm: Number(vol.y), z_mm: Number(vol.z) } : null;
    return {
      name: name.trim(),
      model: model.trim(),
      model_id: modelId,
      description: description.trim(),
      materials: materials.split(",").map((m) => m.trim()).filter(Boolean),
      nozzle_mm: nozzle ? Number(nozzle.replace(",", ".")) : null,
      build_volume: volume,
      price_per_hour: price ? Number(price) : null,
      region: city.trim() && uf.trim() ? { city: city.trim(), state: uf.trim() } : null,
      availability: rows.flatMap((r, i) => (r.on ? [{ weekday: i, start: r.start, end: r.end }] : [])),
      published,
    };
  }

  async function save(published: boolean) {
    setBusy(true);
    setError(null);
    try {
      await api(`/printers/${printer.printer_id}`, { method: "PATCH", body: JSON.stringify(body(published)) });
      setSaved(true);
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadPhoto(file: File) {
    setError(null);
    setSaved(false);
    if (file.size > 5 * 1024 * 1024) {
      setError("A imagem deve ter no máximo 5 MB.");
      return;
    }
    setBusy(true);
    try {
      const form = new FormData();
      form.append("photo", file);
      const uploaded = await api<{ photo_url: string }>(`/printers/${printer.printer_id}/photo`, {
        method: "POST",
        body: form,
      });
      setPhotoUrl(uploaded.photo_url);
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  /** Modelo escolhido no catálogo: volume vem dele; bico e materiais, se estiverem vazios. */
  function pickModel(spec: PrinterModelSpec) {
    setModel(spec.name);
    setModelId(spec.model_id);
    const v = spec.build_volume;
    setVol({ x: String(v.x_mm), y: String(v.y_mm), z: String(v.z_mm) });
    const current = Number(nozzle.replace(",", "."));
    if (!nozzle || !spec.nozzles_mm.includes(current)) {
      const preferred = spec.nozzles_mm.includes(0.4) ? 0.4 : spec.nozzles_mm[0];
      if (preferred) setNozzle(preferred.toLocaleString("pt-BR"));
    }
    if (!materials.trim() && spec.materials.length) setMaterials(spec.materials.join(", "));
    setFilled(true);
  }

  const setRow = (i: number, patch: Partial<DayRow>) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  return (
    <Card>
      <CardTitle aside={printer.published ? <span className="text-xs font-semibold text-emerald-700">publicada no marketplace</span> : <span className="text-xs text-slate-500">rascunho</span>}>
        Dados da máquina
      </CardTitle>
      <div className="space-y-6 p-5">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Nome no marketplace"><input value={name} onChange={(e) => setName(e.target.value)} className={inputClass} /></Field>
          <ModelPicker
            value={model}
            modelId={modelId}
            onText={(text) => {
              setModel(text);
              setModelId(null);
              setFilled(false);
            }}
            onPick={pickModel}
          />
          <Field label="Materiais" hint="Separe por vírgula."><input value={materials} onChange={(e) => setMaterials(e.target.value)} placeholder="PLA, PETG, ABS" className={inputClass} /></Field>
          <Field label="Bico (mm)"><input value={nozzle} onChange={(e) => setNozzle(e.target.value)} placeholder="0,4" inputMode="decimal" className={inputClass} /></Field>
        </div>
        <Field label="Foto do equipamento" hint="JPEG, PNG ou WebP; até 5 MB. A foto é atualizada no marketplace assim que o envio termina.">
          <div className="space-y-3">
            {photoUrl && <img src={photoUrl} alt={`Foto de ${printer.name}`} className="max-h-64 w-full rounded-lg border border-slate-200 object-cover" />}
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void uploadPhoto(file);
                e.currentTarget.value = "";
              }}
              className="block w-full text-sm text-slate-600 file:mr-3 file:rounded-lg file:border-0 file:bg-blue-50 file:px-3 file:py-2 file:font-semibold file:text-blue-700 hover:file:bg-blue-100 disabled:opacity-50"
            />
            {busy && <span className="text-xs text-slate-500">Enviando foto…</span>}
          </div>
        </Field>
        <Field label="Volume útil (mm)" hint={filled ? "Preenchido pelo catálogo. Ajuste se a sua máquina for diferente." : undefined}>
          <div className="grid grid-cols-3 gap-2">
            {(["x", "y", "z"] as const).map((axis) => (
              <input key={axis} value={vol[axis]} onChange={(e) => setVol({ ...vol, [axis]: e.target.value.replace(/\D/g, "") })} placeholder={axis.toUpperCase()} inputMode="numeric" className={inputClass} />
            ))}
          </div>
        </Field>
        <Field label="Descrição"><textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} className={inputClass} placeholder="Acabamento, tolerâncias, observações…" /></Field>

        <div className="grid gap-4 border-t border-slate-100 pt-6 sm:grid-cols-[1fr_2fr_80px]">
          <Field label="Preço (créditos / hora)"><input value={price} onChange={(e) => setPrice(e.target.value.replace(/\D/g, ""))} inputMode="numeric" className={inputClass} /></Field>
          <Field label="Cidade"><input value={city} onChange={(e) => setCity(e.target.value)} className={inputClass} /></Field>
          <Field label="UF"><input value={uf} onChange={(e) => setUf(e.target.value.toUpperCase().slice(0, 2))} className={inputClass} /></Field>
        </div>

        <div className="border-t border-slate-100 pt-6">
          <div className="text-xs font-semibold text-slate-700">Agenda semanal (horário de Brasília)</div>
          <div className="mt-3 space-y-2">
            {rows.map((r, i) => (
              <div key={WEEKDAYS[i]} className="flex items-center gap-3">
                <label className="flex w-28 items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" checked={r.on} onChange={(e) => setRow(i, { on: e.target.checked })} className="h-4 w-4 rounded border-slate-300" />
                  {WEEKDAYS[i]}
                </label>
                <select value={r.start} disabled={!r.on} onChange={(e) => setRow(i, { start: e.target.value })} className={`${inputClass} w-28 font-mono`}>
                  {HALF_HOURS.slice(0, -1).map((h) => <option key={h}>{h}</option>)}
                </select>
                <span className="text-slate-400">até</span>
                <select value={r.end} disabled={!r.on} onChange={(e) => setRow(i, { end: e.target.value })} className={`${inputClass} w-28 font-mono`}>
                  {HALF_HOURS.slice(1).map((h) => <option key={h}>{h === "24:00" ? "24:00" : h}</option>)}
                </select>
              </div>
            ))}
          </div>
        </div>

        <ErrorBox message={error} />
        <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-5">
          {saved && <span className="text-sm text-emerald-700">Salvo.</span>}
          {printer.published ? (
            <>
              <Button variant="secondary" disabled={busy} onClick={() => save(false)}>Tirar do marketplace</Button>
              <Button disabled={busy} onClick={() => save(true)}>Salvar</Button>
            </>
          ) : (
            <>
              <Button variant="secondary" disabled={busy} onClick={() => save(false)}>Salvar rascunho</Button>
              <Button disabled={busy} onClick={() => save(true)}>Salvar e publicar</Button>
            </>
          )}
        </div>
      </div>
    </Card>
  );
}

// ---- status e reservas ------------------------------------------------------------------

function LiveStatus({ printer }: { printer: Printer }) {
  const s = printer.status;
  const online = !!printer.last_seen && Date.now() - new Date(printer.last_seen).getTime() < 90_000;
  const temp = (k: string) => {
    const t = s?.temperatures[k];
    return t?.actual != null ? `${t.actual.toFixed(0)}${t.target ? ` / ${t.target.toFixed(0)}` : ""} °C` : "—";
  };
  return (
    <Card>
      <CardTitle aside={<MachineBadge online={online} state={s?.state ?? null} />}>Agora</CardTitle>
      <div className="grid grid-cols-2 gap-4 p-5 text-sm">
        <div><div className="text-xs text-slate-500">Bico</div><div className="font-mono text-slate-900">{temp("tool0")}</div></div>
        <div><div className="text-xs text-slate-500">Mesa</div><div className="font-mono text-slate-900">{temp("bed")}</div></div>
        <div className="col-span-2">
          <div className="text-xs text-slate-500">Trabalho</div>
          {s?.job?.file_name && ["working", "paused"].includes(s.state) ? (
            <>
              <div className="truncate text-slate-900">{s.job.file_name}</div>
              <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100">
                <div className="h-full bg-blue-600" style={{ width: `${(s.job.progress * 100).toFixed(1)}%` }} />
              </div>
              <div className="mt-1 font-mono text-xs text-slate-500">{(s.job.progress * 100).toFixed(0)}%</div>
            </>
          ) : (
            <div className="text-slate-400">nenhum</div>
          )}
        </div>
        {printer.machine && <FromMachine m={printer.machine} />}
        <Timing printer={printer} />
        <div className="col-span-2 font-mono text-xs text-slate-400">{printer.adapter} · {printer.local_id}</div>
      </div>
    </Card>
  );
}

const MIN_SAMPLES = 3; // igual a TIMING_MIN_SAMPLES no backend

/** Quanto esta máquina leva de verdade em relação à estimativa (pelos recibos). */
function Timing({ printer }: { printer: Printer }) {
  const samples = (printer.timing?.samples ?? []).filter((s) => s.source === "fatiador");
  if (!samples.length) return null;
  const ratios = samples.map((s) => s.actual_s / s.estimated_s).sort((a, b) => a - b);
  const mid = Math.floor(ratios.length / 2);
  const median = ratios.length % 2 ? ratios[mid] : (ratios[mid - 1] + ratios[mid]) / 2;
  const pct = Math.round((median - 1) * 100);
  return (
    <div className="col-span-2 rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
      <div className="mb-1 font-semibold text-slate-700">Tempo real x estimativa do fatiador</div>
      {samples.length < MIN_SAMPLES ? (
        <div>Calibrando: {samples.length} de {MIN_SAMPLES} impressões concluídas. Depois disso, as estimativas das reservas passam a ser corrigidas.</div>
      ) : (
        <div>
          Esta máquina leva <span className="font-mono font-semibold">{pct === 0 ? "o mesmo tempo" : `${Math.abs(pct)}% ${pct > 0 ? "a mais" : "a menos"}`}</span> que o fatiador
          estima ({samples.length} impressões). As reservas já usam essa correção.
        </div>
      )}
    </div>
  );
}

/** Dados lidos da máquina pelo conector: ajudam o dono a conferir o cadastro. */
function FromMachine({ m }: { m: NonNullable<Printer["machine"]> }) {
  const n = (v: number) => v.toLocaleString("pt-BR", { maximumFractionDigits: 1 });
  const l = m.limits;
  return (
    <div className="col-span-2 rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
      <div className="mb-1 font-semibold text-slate-700">Lido da máquina</div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
        {m.model && <><dt className="text-slate-500">Modelo</dt><dd>{m.model}</dd></>}
        {l && (
          <>
            <dt className="text-slate-500">{l.kind === "travel" ? "Eixos" : "Área"}</dt>
            <dd className="font-mono">
              X {n(l.x_min)}–{n(l.x_max)} · Y {n(l.y_min)}–{n(l.y_max)} · Z até {n(l.z_max)} mm{l.round_bed ? " · mesa redonda" : ""}
            </dd>
          </>
        )}
        {l?.max_velocity_mm_s && <><dt className="text-slate-500">Limites</dt><dd className="font-mono">{n(l.max_velocity_mm_s)} mm/s{l.max_accel_mm_s2 ? ` · ${n(l.max_accel_mm_s2)} mm/s²` : ""}</dd></>}
        {m.nozzle_mm && <><dt className="text-slate-500">Bico</dt><dd className="font-mono">{n(m.nozzle_mm)} mm</dd></>}
        {m.firmware && <><dt className="text-slate-500">Firmware</dt><dd>{m.firmware}</dd></>}
      </dl>
      {l?.kind === "travel" && <div className="mt-1 text-slate-500">Os eixos costumam passar um pouco da mesa: o G-code que sair desses limites é recusado.</div>}
    </div>
  );
}

function Received({ printerId }: { printerId: string }) {
  const { data, refresh } = useResource<Reservation[]>(`/printers/${printerId}/reservations`, 10_000);
  const list = [...(data ?? [])].sort((a, b) => b.start.localeCompare(a.start));
  return (
    <Card>
      <CardTitle>Reservas recebidas</CardTitle>
      {!data ? (
        <Loading />
      ) : list.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500">Nenhuma reserva ainda.</div>
      ) : (
        <div className="divide-y divide-slate-100">
          {list.map((r) => (
            <div key={r.reservation_id} className="px-5 py-3">
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-mono text-sm text-slate-900">{fmtRange(r.start, r.end)}</div>
                  <div className="truncate text-xs text-slate-500">{r.file_name} · {credits(r.cost)}</div>
                </div>
                <ReservationBadge state={r.state} />
              </div>
              <ReservationGcodePreview reservationId={r.reservation_id} fileName={r.file_name} available={!!r.file_sha256} />
              <ReservationChat reservationId={r.reservation_id} role="provider" />
              <InvoicePanel r={r} role="provider" onChange={refresh} />
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function ReservationGcodePreview({
  reservationId,
  fileName,
  available,
}: {
  reservationId: string;
  fileName: string;
  available: boolean;
}) {
  const api = useApi();
  const [file, setFile] = useState<Blob | null>(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function showPreview() {
    setError(null);
    if (file) {
      setOpen(true);
      return;
    }

    setLoading(true);
    try {
      const { download_url } = await api<{ download_url: string }>(`/reservations/${reservationId}/gcode`);
      const response = await fetch(download_url);
      if (!response.ok) throw new Error(`Não foi possível carregar o G-code (HTTP ${response.status}).`);
      setFile(await response.blob());
      setOpen(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="mt-3">
      <button
        type="button"
        disabled={!available || loading}
        onClick={() => (open ? setOpen(false) : void showPreview())}
        className="inline-flex items-center gap-1.5 text-xs font-semibold text-blue-700 hover:text-blue-900 disabled:cursor-not-allowed disabled:text-slate-400"
      >
        <Eye className="h-4 w-4" />
        {loading ? "Carregando G-code…" : open ? "Fechar visualização 3D" : "Visualizar G-code em 3D"}
      </button>
      {!available && <span className="ml-2 text-xs text-slate-500">Aguardando envio do arquivo.</span>}
      {error && <p role="alert" className="mt-2 text-xs text-red-700">{error}</p>}
      {open && file && <div className="mt-3"><GcodeViewer file={file} fileName={fileName} /></div>}
    </div>
  );
}
