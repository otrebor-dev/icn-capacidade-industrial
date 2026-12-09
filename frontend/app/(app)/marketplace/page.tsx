"use client";

import { Eye, FileText, MapPin, Printer as PrinterIcon, Search, X, Wrench } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Card, Empty, ErrorBox, inputClass, Loading, MachineBadge, PageHeader } from "@/components/ui";
import { useResource, type PublicPrinter } from "@/lib/api";

export default function MarketplacePage() {
  const [uf, setUf] = useState("");
  const [kind, setKind] = useState("");
  const [material, setMaterial] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [onlineOnly, setOnlineOnly] = useState(false);
  const [q, setQ] = useState("");

  const query = new URLSearchParams();
  if (uf) query.set("state", uf);
  if (kind) query.set("kind", kind);
  if (material) query.set("material", material);
  if (maxPrice) query.set("max_price", maxPrice);
  if (onlineOnly) query.set("online", "true");
  const { data, error, loading } = useResource<PublicPrinter[]>(`/marketplace/printers?${query}`, 20_000);

  const printers = useMemo(() => {
    const term = q.trim().toLowerCase();
    return (data ?? []).filter((p) =>
      !term || `${p.name} ${p.model} ${p.region.city} ${p.description}`.toLowerCase().includes(term),
    );
  }, [data, q]);
  const online = printers.filter((p) => p.online).length;

  return (
    <>
      <PageHeader
        title="Máquinas disponíveis"
        subtitle="Impressoras 3D e CNCs com horário livre. O preço é em créditos por hora e é cobrado em blocos de 30 minutos."
        aside={
          <div className="text-right font-mono text-xs tabular-nums text-slate-600">
            <span className="font-semibold text-slate-900">{printers.length}</span> máquinas ·{" "}
            <span className="font-semibold text-emerald-700">{online}</span> online agora
          </div>
        }
      />

      <Card className="grid grid-cols-1 gap-3 p-4 md:grid-cols-12">
        <div className="relative md:col-span-4">
          <Search className="absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Buscar por nome, modelo ou cidade…" className={`${inputClass} pl-9`} />
        </div>
        <select value={uf} onChange={(e) => setUf(e.target.value)} className={`${inputClass} md:col-span-2`} aria-label="Estado">
          <option value="">Todos os estados</option>
          {["SP", "RJ", "MG", "PR", "SC", "RS", "BA", "PE", "CE", "DF", "GO", "ES", "AM", "PA"].map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} className={`${inputClass} md:col-span-2`} aria-label="Tipo">
          <option value="">Todos os tipos</option>
          <option value="printer_3d">Impressora 3D</option>
          <option value="cnc">CNC</option>
        </select>
        <input value={material} onChange={(e) => setMaterial(e.target.value)} placeholder="Material (PLA, PETG…)" className={`${inputClass} md:col-span-2`} />
        <input value={maxPrice} onChange={(e) => setMaxPrice(e.target.value.replace(/\D/g, ""))} placeholder="Até X créditos/h" inputMode="numeric" className={`${inputClass} md:col-span-2`} />
        <label className="flex items-center gap-2 text-sm text-slate-700 md:col-span-12">
          <input type="checkbox" checked={onlineOnly} onChange={(e) => setOnlineOnly(e.target.checked)} className="h-4 w-4 rounded border-slate-300" />
          Só máquinas online agora
        </label>
      </Card>

      <ErrorBox message={error} />
      {loading && !data ? (
        <Loading />
      ) : printers.length === 0 ? (
        <Empty title="Nenhuma máquina encontrada">Tente tirar alguns filtros.</Empty>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {printers.map((p) => <PrinterCard key={p.printer_id} printer={p} />)}
        </div>
      )}
    </>
  );
}

function PrinterCard({ printer: p }: { printer: PublicPrinter }) {
  const Icon = p.kind === "cnc" ? Wrench : PrinterIcon;
  const [photoPreview, setPhotoPreview] = useState(false);

  useEffect(() => {
    if (!photoPreview) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setPhotoPreview(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [photoPreview]);

  return (
    <article className="group flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white transition-colors hover:border-blue-400">
      {p.photo_url && (
        <div className="relative h-36 w-full">
          <img src={p.photo_url} alt={`Foto de ${p.name}`} loading="lazy" className="h-full w-full object-cover" />
          <button
            type="button"
            onClick={() => setPhotoPreview(true)}
            aria-label={`Ver foto de ${p.name} em tamanho original`}
            className="absolute right-3 bottom-3 inline-flex items-center gap-1.5 rounded-lg bg-slate-950/75 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-950"
          >
            <Eye className="h-4 w-4" /> Ver foto
          </button>
        </div>
      )}
      <Link href={`/marketplace/maquina?id=${p.printer_id}`} className="flex flex-1 flex-col">
      <div className="flex items-start justify-between gap-3 border-b border-slate-100 p-5">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-600 group-hover:bg-blue-50 group-hover:text-blue-700">
            <Icon className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="truncate font-display text-base font-semibold text-slate-900">{p.name}</div>
            <div className="truncate text-xs text-slate-500">{p.model || (p.kind === "cnc" ? "CNC" : "Impressora 3D")}</div>
          </div>
        </div>
        <MachineBadge online={p.online} state={p.state} />
      </div>
      <div className="flex flex-1 flex-col gap-3 p-5">
        <div className="flex items-center gap-1.5 text-sm text-slate-600">
          <MapPin className="h-4 w-4 text-slate-400" /> {p.region.city} · {p.region.state}
          {p.issues_invoice && (
            <span className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-emerald-700" title="O fornecedor tem CNPJ e pode emitir a nota fiscal de serviço">
              <FileText className="h-3.5 w-3.5" /> Emite NFS-e
            </span>
          )}
        </div>
        {p.materials.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {p.materials.slice(0, 5).map((m) => (
              <span key={m} className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">{m}</span>
            ))}
          </div>
        )}
        {p.build_volume && (
          <div className="font-mono text-xs text-slate-500">
            Volume {p.build_volume.x_mm}×{p.build_volume.y_mm}×{p.build_volume.z_mm} mm
          </div>
        )}
        <div className="mt-auto flex items-end justify-between pt-2">
          <div>
            <span className="font-mono text-xl font-semibold tabular-nums text-slate-900">{p.price_per_hour}</span>
            <span className="ml-1 text-xs text-slate-500">créditos / hora</span>
          </div>
          <span className="text-sm font-semibold text-blue-700 group-hover:underline">Reservar →</span>
        </div>
      </div>
      </Link>
      {photoPreview && p.photo_url && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Foto de ${p.name}`}
          onClick={(event) => {
            if (event.target === event.currentTarget) setPhotoPreview(false);
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4"
        >
          <button
            type="button"
            onClick={() => setPhotoPreview(false)}
            aria-label="Fechar visualização da foto"
            className="absolute top-4 right-4 rounded-full bg-white/10 p-2 text-white hover:bg-white/20"
          >
            <X className="h-6 w-6" />
          </button>
          <div className="flex max-h-full max-w-full flex-col items-center gap-2">
            <img src={p.photo_url} alt={`Foto de ${p.name} em tamanho original`} className="max-h-[85vh] max-w-[90vw] object-contain" />
            <p className="text-sm text-white">{p.name} · visualização sem corte</p>
          </div>
        </div>
      )}
    </article>
  );
}
