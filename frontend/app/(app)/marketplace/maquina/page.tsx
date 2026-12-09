"use client";

import { Show, SignInButton } from "@clerk/react";
import { ArrowLeft, CircleCheck, CircleX, Clock, FileText, FileUp, MapPin, Ruler, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useSearchParams, useRouter } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { Button, Card, CardTitle, ErrorBox, Loading, MachineBadge } from "@/components/ui";
import { GcodeViewer } from "@/components/GcodeViewer";
import {
  uploadToUrl,
  useApi,
  useResource,
  type CompanyView,
  type PublicPrinter,
  type ReservationCreated,
  type Slot,
  type UploadCheck,
  type UploadCreated,
  type WalletView,
} from "@/lib/api";
import { credits, fmtDuration, fmtTime, slicerName, todaySP, WEEKDAYS } from "@/lib/format";

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <PrinterPage />
    </Suspense>
  );
}

function PrinterPage() {
  const id = useSearchParams().get("id") ?? "";
  const { data: printer, error } = useResource<PublicPrinter>(`/marketplace/printers/${id}`, 30_000);

  if (error) return <ErrorBox message={error} />;
  if (!printer) return <Loading />;

  return (
    <>
      <Link href="/marketplace" className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-slate-900">
        <ArrowLeft className="h-4 w-4" /> Voltar ao marketplace
      </Link>
      <div className="grid gap-6 lg:grid-cols-[1fr_1.4fr]">
        <Details printer={printer} />
        <Booking printer={printer} />
      </div>
    </>
  );
}

function Details({ printer: p }: { printer: PublicPrinter }) {
  return (
    <Card className="h-fit">
      {p.photo_url && <img src={p.photo_url} alt={`Foto de ${p.name}`} className="max-h-80 w-full rounded-t-xl object-cover" />}
      <div className="space-y-4 p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="font-display text-2xl font-bold text-slate-900">{p.name}</h1>
            <p className="text-sm text-slate-500">{p.model || (p.kind === "cnc" ? "CNC" : "Impressora 3D")}</p>
          </div>
          <MachineBadge online={p.online} state={p.state} />
        </div>
        <div className="flex items-center gap-1.5 text-sm text-slate-600">
          <MapPin className="h-4 w-4 text-slate-400" /> {p.region.city} · {p.region.state}
        </div>
        <div>
          <span className="font-mono text-3xl font-semibold tabular-nums text-slate-900">{p.price_per_hour}</span>
          <span className="ml-1.5 text-sm text-slate-500">créditos por hora</span>
        </div>
        {p.description && <p className="text-sm leading-relaxed text-slate-700">{p.description}</p>}
      </div>
      <dl className="grid grid-cols-2 gap-4 border-t border-slate-100 p-5 text-sm">
        <div>
          <dt className="text-xs text-slate-500">Materiais</dt>
          <dd className="mt-0.5 font-medium text-slate-900">{p.materials.join(", ") || "—"}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Volume útil</dt>
          <dd className="mt-0.5 font-mono text-slate-900">
            {p.build_volume ? `${p.build_volume.x_mm}×${p.build_volume.y_mm}×${p.build_volume.z_mm} mm` : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Bico</dt>
          <dd className="mt-0.5 font-mono text-slate-900">{p.nozzle_mm ? `${p.nozzle_mm} mm` : "—"}</dd>
        </div>
        <div className="col-span-2">
          <dt className="text-xs text-slate-500">Nota fiscal</dt>
          <dd className={`mt-0.5 inline-flex items-center gap-1.5 font-medium ${p.issues_invoice ? "text-emerald-700" : "text-slate-600"}`}>
            <FileText className="h-4 w-4" />
            {p.issues_invoice ? "Emite NFS-e (fornecedor com CNPJ)" : "Não emite NFS-e (fornecedor sem CNPJ cadastrado)"}
          </dd>
        </div>
      </dl>
      <div className="border-t border-slate-100 p-5">
        <div className="text-xs font-semibold text-slate-700">Horário de atendimento</div>
        <ul className="mt-2 space-y-1 text-sm">
          {WEEKDAYS.map((day, i) => {
            const windows = p.availability.filter((w) => w.weekday === i);
            return (
              <li key={day} className="flex justify-between">
                <span className="text-slate-600">{day}</span>
                <span className="font-mono text-slate-900">
                  {windows.length ? windows.map((w) => `${w.start}–${w.end}`).join(", ") : <span className="text-slate-400">fechado</span>}
                </span>
              </li>
            );
          })}
        </ul>
      </div>
    </Card>
  );
}

function dayLabel(iso: string, i: number): string {
  if (i === 0) return "Hoje";
  if (i === 1) return "Amanhã";
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d, 12));
  return new Intl.DateTimeFormat("pt-BR", { weekday: "short", day: "2-digit", timeZone: "UTC" }).format(date);
}

type Checked = { uploadId: string; file: File; result: UploadCheck };

function Booking({ printer }: { printer: PublicPrinter }) {
  const api = useApi();
  const router = useRouter();
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => todaySP(i)), []);
  const [day, setDay] = useState(days[0]);
  const [first, setFirst] = useState<number | null>(null);
  const [last, setLast] = useState<number | null>(null);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { data: slots, loading } = useResource<Slot[]>(`/marketplace/printers/${printer.printer_id}/slots?day=${day}`);
  const { data: company } = useResource<CompanyView>("/company");
  const invoiceConflict = !!company?.company.requires_invoice && !printer.issues_invoice;

  const selected = useMemo(() => {
    if (!slots || first === null) return null;
    const end = last ?? first;
    const [a, b] = [Math.min(first, end), Math.max(first, end)];
    for (let i = a; i < b; i++) {
      if (slots[i].end !== slots[i + 1].start) return null; // não contínuo
    }
    return { start: slots[a].start, end: slots[b].end, a, b };
  }, [slots, first, last]);
  const hoursSelected = selected ? (new Date(selected.end).getTime() - new Date(selected.start).getTime()) / 3_600_000 : 0;
  const cost = Math.ceil(hoursSelected * printer.price_per_hour);
  const result = checked?.result ?? null;
  const blocked = !!result?.problems.length;
  const short = !!(result?.needed_s && selected && hoursSelected * 3600 < result.needed_s);

  /** Envia o arquivo e confere contra esta impressora, antes de escolher o horário. */
  async function chooseFile(file: File) {
    setError(null);
    setChecked(null);
    try {
      setBusy("Enviando o arquivo…");
      const up = await api<UploadCreated>("/uploads", { method: "POST" });
      await uploadToUrl(up.upload_url, file);
      setBusy("Conferindo o arquivo…");
      const check = await api<UploadCheck>(`/uploads/${up.upload_id}/check`, {
        method: "POST",
        body: JSON.stringify({ printer_id: printer.printer_id }),
      });
      setChecked({ uploadId: up.upload_id, file, result: check });
      setFirst(null);
      setLast(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  /** Com o tempo do arquivo conhecido, um clique já marca os blocos necessários. */
  function pick(i: number) {
    setError(null);
    const n = result?.suggested_slots;
    if (slots && n && (first === null || last !== null)) {
      const end = i + n - 1;
      const fits = end < slots.length && slots.slice(i, end).every((s, k) => s.end === slots[i + k + 1].start);
      setFirst(i);
      setLast(fits ? end : null);
      if (!fits) setError(`A partir deste horário não há ${n} blocos seguidos livres. Escolha outro início ou marque o fim manualmente.`);
      return;
    }
    if (first === null || last !== null) {
      setFirst(i);
      setLast(null);
    } else {
      setLast(i);
    }
  }

  async function book() {
    if (!selected || !checked || blocked) return;
    setError(null);
    try {
      setBusy("Reservando…");
      const created = await api<ReservationCreated>("/reservations", {
        method: "POST",
        body: JSON.stringify({
          printer_id: printer.printer_id,
          start: selected.start,
          end: selected.end,
          file_name: checked.file.name.replace(/[\\/]/g, "_"),
          upload_id: checked.uploadId,
        }),
      });
      router.push(`/reservas?nova=${created.reservation.reservation_id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(null);
    }
  }

  return (
    <Card>
      <CardTitle>Reservar horário</CardTitle>
      <div className="space-y-5 p-5">
        {invoiceConflict && (
          <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              Sua empresa exige NFS-e para liberar o pagamento, mas este fornecedor não cadastrou CNPJ e não consegue emitir a nota. Se
              reservar, depois da impressão os créditos ficam bloqueados esperando uma nota que não vai chegar. Prefira uma máquina marcada
              com <b>Emite NFS-e</b>, ou desmarque a exigência em <Link href="/empresa" className="font-semibold underline">Empresa e ERP</Link>.
            </span>
          </div>
        )}
        <div>
          <div className="mb-2 text-xs font-semibold text-slate-700">1. O arquivo</div>
          <Show when="signed-in">
            <label className={`flex items-center gap-3 rounded-lg border border-dashed px-4 py-4 ${busy ? "cursor-wait border-slate-200" : "cursor-pointer border-slate-300 hover:border-blue-400"}`}>
              <FileUp className="h-5 w-5 text-slate-400" />
              <span className="text-sm text-slate-700">
                {busy && !checked ? busy : checked ? <><span className="font-semibold">{checked.file.name}</span> · {(checked.file.size / 1024).toFixed(0)} KB · <span className="text-blue-700">trocar</span></> : "Escolher o G-code (já fatiado para esta máquina)"}
              </span>
              <input type="file" accept=".gcode,.gco,.g,.nc,.ngc,.tap" className="hidden" disabled={busy !== null} onChange={(e) => e.target.files?.[0] && chooseFile(e.target.files[0])} />
            </label>
          </Show>
          <Show when="signed-out">
            <div className="rounded-lg border border-dashed border-slate-300 px-4 py-4 text-sm text-slate-600">
              <SignInButton mode="modal"><button type="button" className="font-semibold text-blue-700 underline">Entre</button></SignInButton> para enviar o arquivo e ver quanto tempo ele precisa nesta máquina.
            </div>
          </Show>
          {checked && <GcodeViewer file={checked.file} fileName={checked.file.name} />}
          {result && <CheckResult result={result} />}
        </div>

        <div>
          <div className="mb-2 text-xs font-semibold text-slate-700">2. O horário</div>
          <div className="flex gap-2 overflow-x-auto pb-1">
            {days.map((d, i) => (
              <button
                key={d}
                type="button"
                onClick={() => { setDay(d); setFirst(null); setLast(null); }}
                className={`shrink-0 rounded-lg border px-3 py-2 text-sm font-medium capitalize ${
                  d === day ? "border-blue-600 bg-blue-600 text-white" : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {dayLabel(d, i)}
              </button>
            ))}
          </div>
          <div className="mb-2 mt-3 text-xs text-slate-500">
            {result?.suggested_slots
              ? `Clique no horário de início: marcamos ${result.suggested_slots} ${result.suggested_slots === 1 ? "bloco" : "blocos"} de 30 minutos, o tempo do arquivo com folga.`
              : "Clique no horário de início e depois no último bloco. Cada bloco tem 30 minutos."}
          </div>
          {loading && !slots ? (
            <Loading />
          ) : !slots?.length ? (
            <div className="rounded-lg border border-dashed border-slate-300 px-4 py-8 text-center text-sm text-slate-500">Sem horários livres neste dia.</div>
          ) : (
            <div className="grid grid-cols-4 gap-2 sm:grid-cols-6">
              {slots.map((s, i) => {
                const inRange = selected && i >= selected.a && i <= selected.b;
                return (
                  <button
                    key={s.start}
                    type="button"
                    onClick={() => pick(i)}
                    className={`rounded-lg border px-2 py-2 font-mono text-sm tabular-nums transition-colors ${
                      inRange ? "border-blue-600 bg-blue-600 text-white" : i === first ? "border-blue-600 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-800 hover:border-blue-400"
                    }`}
                  >
                    {fmtTime(s.start)}
                  </button>
                );
              })}
            </div>
          )}
          {first !== null && last !== null && !selected && (
            <p className="mt-2 text-sm text-amber-700">Esse intervalo tem horários ocupados no meio. Escolha blocos seguidos.</p>
          )}
          {short && result?.needed_s && (
            <p className="mt-2 text-sm text-amber-700">O horário escolhido é menor que as {fmtDuration(result.needed_s)} que o arquivo precisa.</p>
          )}
        </div>

        <div className="flex flex-col gap-4 rounded-lg bg-slate-50 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="text-sm text-slate-700">
            {selected ? (
              <>
                <span className="font-mono font-semibold">{fmtTime(selected.start)}–{fmtTime(selected.end)}</span> ·{" "}
                {hoursSelected.toLocaleString("pt-BR")} h ·{" "}
                <span className="font-mono font-semibold text-blue-700">{credits(cost)}</span>
                <Show when="signed-in"><WalletHint cost={cost} /></Show>
              </>
            ) : checked ? (
              "Escolha um horário."
            ) : (
              "Envie o arquivo e escolha um horário."
            )}
          </div>
          <Show when="signed-in">
            <Button onClick={book} disabled={!selected || !checked || blocked || short || busy !== null}>{checked && busy ? busy : "Reservar"}</Button>
          </Show>
          <Show when="signed-out">
            <SignInButton mode="modal">
              <Button>Entrar para reservar</Button>
            </SignInButton>
          </Show>
        </div>
        <ErrorBox message={error} />
      </div>
    </Card>
  );
}

/** Resultado da conferência: tempo necessário, tamanho da peça, problemas e avisos. */
function CheckResult({ result: r }: { result: UploadCheck }) {
  const a = r.analysis;
  const b = a.bounds;
  const who = a.estimate_source === "fatiador" ? (a.slicer ? slicerName(a.slicer) : "fatiador") : "cálculo pelos movimentos";
  return (
    <div className={`mt-3 space-y-2 rounded-lg border p-4 text-sm ${r.problems.length ? "border-red-200 bg-red-50" : "border-emerald-200 bg-emerald-50"}`}>
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-slate-800">
        {r.needed_s !== null && (
          <span className="inline-flex items-center gap-1.5">
            <Clock className="h-4 w-4 text-slate-500" />
            <span className="font-mono font-semibold">{a.estimate_source === "calculado" && !a.adjusted_s ? "≈ " : ""}{fmtDuration(r.needed_s)}</span>
            <span className="text-xs text-slate-500">
              {a.adjusted_s && a.estimated_s ? `(${who}: ${fmtDuration(a.estimated_s)}, ajustado pelo histórico desta máquina)` : `(${who})`}
            </span>
          </span>
        )}
        {b && (
          <span className="inline-flex items-center gap-1.5 font-mono">
            <Ruler className="h-4 w-4 text-slate-500" />
            {Math.round(b.x_max - b.x_min)}×{Math.round(b.y_max - b.y_min)}×{Math.round(b.z_max)} mm
          </span>
        )}
      </div>
      {r.problems.length === 0 && b && <div className="flex items-center gap-1.5 text-emerald-800"><CircleCheck className="h-4 w-4" /> Cabe na mesa desta máquina.</div>}
      {r.problems.map((p) => (
        <div key={p} className="flex items-start gap-1.5 text-red-800"><CircleX className="mt-0.5 h-4 w-4 shrink-0" /> {p}</div>
      ))}
      {a.warnings.map((w) => (
        <div key={w} className="flex items-start gap-1.5 text-amber-800"><TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" /> {w}</div>
      ))}
    </div>
  );
}

function WalletHint({ cost }: { cost: number }) {
  const { data } = useResource<WalletView>("/wallet");
  if (!data) return null;
  if (data.wallet.balance >= cost) return <span className="ml-2 text-xs text-slate-500">(saldo {data.wallet.balance})</span>;
  return (
    <span className="ml-2 text-xs text-amber-700">
      saldo insuficiente ({data.wallet.balance}). <Link href="/carteira" className="font-semibold underline">Comprar créditos</Link>
    </span>
  );
}
