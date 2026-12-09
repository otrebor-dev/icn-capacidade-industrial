"use client";

import { Clock, FileUp, Ruler, ShieldCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { RequireAuth } from "@/components/AppShell";
import { InvoicePanel } from "@/components/InvoicePanel";
import { ReservationChat } from "@/components/ReservationChat";
import { Button, Card, Empty, ErrorBox, Loading, PageHeader, ReservationBadge } from "@/components/ui";
import { uploadToUrl, useApi, useResource, type GcodeAnalysis, type Reservation } from "@/lib/api";
import { credits, fmtDuration, fmtRange, shortHash, slicerName } from "@/lib/format";

export default function ReservationsPage() {
  return (
    <>
      <PageHeader title="Minhas reservas" subtitle="Acompanhe seus trabalhos. Os créditos ficam bloqueados até o recibo da máquina chegar." />
      <RequireAuth reason="Entre para ver suas reservas.">
        <Suspense fallback={<Loading />}>
          <List />
        </Suspense>
      </RequireAuth>
    </>
  );
}

function List() {
  const highlight = useSearchParams().get("nova");
  const { data, error, loading, refresh } = useResource<Reservation[]>("/reservations", 5_000);
  if (loading && !data) return <Loading />;
  const sorted = [...(data ?? [])].sort((a, b) => b.start.localeCompare(a.start));
  return (
    <>
      <ErrorBox message={error} />
      {highlight && <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">Reserva feita. No horário, a máquina baixa o arquivo e começa sozinha.</div>}
      {sorted.length === 0 ? (
        <Empty title="Nenhuma reserva ainda">
          <Link href="/marketplace" className="font-semibold text-blue-700 underline">Encontre uma máquina no marketplace</Link>
        </Empty>
      ) : (
        <div className="space-y-3">
          {sorted.map((r) => <Row key={r.reservation_id} r={r} highlight={r.reservation_id === highlight} onChange={refresh} />)}
        </div>
      )}
    </>
  );
}

function Row({ r, highlight, onChange }: { r: Reservation; highlight: boolean; onChange: () => void }) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canCancel = ["booked", "ready", "dispatched", "running"].includes(r.state) && !r.cancel_requested;

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onChange();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function upload(file: File) {
    await run(async () => {
      const { upload_url } = await api<{ upload_url: string }>(`/reservations/${r.reservation_id}/upload-url`, { method: "POST" });
      await uploadToUrl(upload_url, file);
      await api(`/reservations/${r.reservation_id}/submit`, { method: "POST" });
    });
  }

  return (
    <Card className={highlight ? "ring-2 ring-blue-600" : ""}>
      <div className="flex flex-col gap-4 p-5 md:flex-row md:items-center md:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-semibold text-slate-900">{fmtRange(r.start, r.end)}</span>
            <ReservationBadge state={r.state} />
            {r.cancel_requested && <span className="text-xs text-amber-700">cancelamento pedido</span>}
          </div>
          <div className="truncate text-sm text-slate-600">
            {r.file_name} · <span className="font-mono">{credits(r.cost)}</span>
            {r.file_sha256 && <span className="ml-2 font-mono text-xs text-slate-400">sha256 {shortHash(r.file_sha256)}</span>}
          </div>
          {r.analysis && <Analysis a={r.analysis} />}
          {r.receipt && (
            <Link href={`/recibos/ver?id=${r.reservation_id}`} className="inline-flex items-center gap-1.5 text-xs font-semibold text-blue-700 hover:underline">
              <ShieldCheck className="h-3.5 w-3.5" /> Recibo {r.receipt_valid ? "válido" : "inválido"} · {shortHash(r.receipt.receipt_sha256)}
            </Link>
          )}
          <ReservationChat reservationId={r.reservation_id} role="consumer" />
          {r.state === "failed" && r.receipt_problems.length > 0 && (
            <div className="text-xs text-red-700">{r.receipt_problems.join("; ")} (créditos devolvidos)</div>
          )}
          <InvoicePanel r={r} role="consumer" onChange={onChange} />
        </div>
        <div className="flex shrink-0 gap-2">
          {r.state === "booked" && (
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg bg-blue-600 px-3.5 py-2 text-sm font-semibold text-white hover:bg-blue-700">
              <FileUp className="h-4 w-4" /> Enviar G-code
              <input type="file" className="hidden" disabled={busy} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
            </label>
          )}
          {canCancel && (
            <Button variant="danger" disabled={busy} onClick={() => run(() => api(`/reservations/${r.reservation_id}/cancel`, { method: "POST" }))}>
              Cancelar
            </Button>
          )}
        </div>
      </div>
      {error && <div className="px-5 pb-4"><ErrorBox message={error} /></div>}
    </Card>
  );
}

/** O que a plataforma leu do G-code: tempo estimado, tamanho da peça e avisos. */
function Analysis({ a }: { a: GcodeAnalysis }) {
  const b = a.bounds;
  return (
    <div className="space-y-1 text-xs text-slate-600">
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {a.estimated_s !== null && (
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3.5 w-3.5 text-slate-400" />
            {a.estimate_source === "calculado" && !a.adjusted_s ? "≈ " : ""}
            {fmtDuration(a.adjusted_s ?? a.estimated_s)}
            <span className="text-slate-400">
              {a.adjusted_s
                ? `(${a.estimate_source === "fatiador" ? (a.slicer ? slicerName(a.slicer) : "fatiador") : "movimentos"}: ${fmtDuration(a.estimated_s)}, ajustado pelo histórico da máquina)`
                : a.estimate_source === "fatiador" ? (a.slicer ? `(${slicerName(a.slicer)})` : "(fatiador)") : "(pelos movimentos)"}
            </span>
          </span>
        )}
        {b && (
          <span className="inline-flex items-center gap-1 font-mono">
            <Ruler className="h-3.5 w-3.5 text-slate-400" />
            {Math.round(b.x_max - b.x_min)}×{Math.round(b.y_max - b.y_min)}×{Math.round(b.z_max)} mm
          </span>
        )}
        {a.max_nozzle_c && <span>bico {a.max_nozzle_c} °C{a.max_bed_c ? ` · mesa ${a.max_bed_c} °C` : ""}</span>}
      </div>
      {a.warnings.map((w) => (
        <div key={w} className="flex items-start gap-1 text-amber-700">
          <TriangleAlert className="mt-px h-3.5 w-3.5 shrink-0" /> {w}
        </div>
      ))}
    </div>
  );
}
