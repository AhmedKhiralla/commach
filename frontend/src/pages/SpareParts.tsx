// The spare parts store: catalogue with reorder levels, stock on hand from an append-only ledger, receipts, stock
// counts, issues to work orders and PM tasks, and what the planned PM work of the next 90 days needs.
import { useState } from "react";
import { LuArrowLeft, LuClipboardCheck, LuPackage, LuPackagePlus, LuPencil, LuPlus } from "react-icons/lu";
import { Badge, Button, Dialog, Empty, LoadError, LoadingRows, Notice, PageHead, Sheet, Switch, TextField, errorText, useLoad, useToast } from "../components/ui";
import { get, patch, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link, navigate } from "../lib/router";
import { useSession } from "../lib/session";
import type { StringKey } from "../lib/strings";

type State = "ok" | "low" | "out";
interface PartRow {
  id: string; site_id: string; site_code: string; code: string; name_en: string; name_ar: string | null; part_no: string | null; manufacturer: string | null;
  unit: string; store_location: string | null; min_qty: number; reorder_qty: number | null; unit_cost: number | null; critical: boolean; active: boolean;
  on_hand: number; state: State; needed_90d: number; shortfall_90d: number; notes: string | null; asset_ids: string[]; last_move: string | null;
}
interface Move { id: number; kind: "receipt" | "issue" | "return" | "adjust"; qty: number; balance_after: number; ref_type: string | null; ref_id: string | null;
  ref_label: string | null; doc_no: string | null; reason: string | null; user_name: string | null; created_at: string; source: string }
interface PartDetail extends PartRow {
  movements: Move[]; assets: { id: string; code: string; name_en: string; status: string }[];
  forecast: { qty: number; tasks: { id: string; number: string; due_date: string; asset_code: string; qty: number }[] };
  can_admin: boolean; can_receive: boolean;
}
const TONE: Record<State, "danger" | "warn" | "ok"> = { out: "danger", low: "warn", ok: "ok" };
const n = (v: number | string | null | undefined) => (v == null ? "—" : String(Number(v)));

export function SpareParts() {
  const { t, lang } = useI18n();
  const [state, setState] = useState<"" | "low" | "short" | "critical">("");
  const [q, setQ] = useState("");
  const d = useLoad(() => get<{ items: PartRow[]; counts: Record<string, number>; can_admin: boolean }>(`/api/spare-parts?${state ? `state=${state}&` : ""}q=${encodeURIComponent(q)}`), [state, q]);
  const [adding, setAdding] = useState(false);
  const c = d.data?.counts;
  return (
    <>
      <PageHead title={t("sp.title")} lead={t("sp.lead")} actions={d.data?.can_admin && <Button variant="primary" icon={<LuPlus />} onClick={() => setAdding(true)}>{t("sp.add")}</Button>} />
      <div className="panel">
        {c && (
          <div className="cm-kpis" style={{ borderTop: 0, borderBottom: "1px solid var(--line)" }}>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "" ? "on" : ""}`} onClick={() => setState("")}><strong>{c.total}</strong><span>{t("sp.k.total")}</span></button>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "low" ? "on" : ""}`} onClick={() => setState("low")}><strong className={c.low + c.out ? "text-warn" : undefined}>{c.low + c.out}</strong>
              <span>{t("sp.k.low")}</span>{c.out > 0 && <span className="small text-danger">{t("sp.k.out", { n: c.out })}</span>}</button>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "short" ? "on" : ""}`} onClick={() => setState("short")}><strong className={c.short ? "text-danger" : undefined}>{c.short}</strong><span>{t("sp.k.short")}</span></button>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "critical" ? "on" : ""}`} onClick={() => setState("critical")}><strong className={c.critical_low ? "text-danger" : undefined}>{c.critical_low}</strong><span>{t("sp.k.critical")}</span></button>
          </div>
        )}
        <div className="toolbar"><input className="input" type="search" style={{ maxWidth: 280 }} placeholder={t("sp.search")} aria-label={t("sp.search")} value={q} onChange={(e) => setQ(e.target.value)} /></div>
        {d.error ? <LoadError error={d.error} onRetry={d.reload} /> : !d.data ? <LoadingRows rows={6} cols={6} /> : d.data.items.length === 0 ? (
          <Empty icon={<LuPackage />} title={t("sp.empty")} body={t("sp.emptyBody")} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>{t("sp.col.part")}</th><th>{t("pmt.partNo")}</th><th>{t("sp.col.location")}</th><th className="num">{t("sp.col.onHand")}</th>
                <th className="num">{t("sp.col.min")}</th><th className="num">{t("sp.col.need")}</th><th>{t("sp.col.state")}</th></tr></thead>
              <tbody>
                {d.data.items.map((p) => (
                  <tr key={p.id} className="row-link" onClick={() => navigate(`/maintenance/parts/${p.id}`)}>
                    <td><Link to={`/maintenance/parts/${p.id}`} className="mono-id" onClick={(e) => e.stopPropagation()}>{p.code}</Link>
                      {p.critical && <Badge tone="danger">{t("sp.critical")}</Badge>}
                      <div className="small">{lang === "ar" && p.name_ar ? p.name_ar : p.name_en}</div></td>
                    <td className="small mono-id">{p.part_no ?? "—"}<div className="subtle">{p.manufacturer}</div></td>
                    <td className="small">{p.store_location ?? "—"}</td>
                    <td className="num"><strong>{n(p.on_hand)}</strong> <span className="small subtle">{p.unit}</span></td>
                    <td className="num small">{n(p.min_qty)}</td>
                    <td className="num small">{Number(p.needed_90d) ? <>{n(p.needed_90d)}{Number(p.shortfall_90d) > 0 && <div className="text-danger">{t("sp.short", { n: n(p.shortfall_90d) })}</div>}</> : "—"}</td>
                    <td><Badge tone={TONE[p.state]} dot>{t(`sp.st.${p.state}` as StringKey)}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {adding && <PartSheet onClose={() => setAdding(false)} onDone={(p) => navigate(`/maintenance/parts/${p.id}`)} />}
    </>
  );
}

function PartSheet({ part, onClose, onDone }: { part?: PartDetail; onClose: () => void; onDone: (p: PartDetail) => void }) {
  const { t } = useI18n();
  const { me } = useSession();
  const sites = me?.sites ?? [];
  const [f, setF] = useState({
    site_id: part?.site_id ?? sites[0]?.id ?? "", code: part?.code ?? "", name_en: part?.name_en ?? "", name_ar: part?.name_ar ?? "", part_no: part?.part_no ?? "",
    manufacturer: part?.manufacturer ?? "", unit: part?.unit ?? "pcs", store_location: part?.store_location ?? "", min_qty: part ? n(part.min_qty) : "0",
    reorder_qty: part?.reorder_qty != null ? n(part.reorder_qty) : "", critical: part?.critical ?? false, notes: part?.notes ?? "", opening_qty: "",
  });
  const [assetQ, setAssetQ] = useState("");
  const [fits, setFits] = useState<{ id: string; code: string }[]>(part?.assets.map((a) => ({ id: a.id, code: a.code })) ?? []);
  const hits = useLoad(() => (assetQ.trim().length < 2 ? Promise.resolve({ items: [] as { id: string; code: string; name_en: string; site_id: string }[] })
    : get<{ items: { id: string; code: string; name_en: string; site_id: string }[] }>(`/api/assets?q=${encodeURIComponent(assetQ.trim())}&limit=8`)), [assetQ]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof typeof f, v: string | boolean) => setF((x) => ({ ...x, [k]: v }));
  const save = async () => {
    setBusy(true); setErr(null);
    const body = { name_en: f.name_en.trim(), name_ar: f.name_ar.trim() || null, part_no: f.part_no.trim() || null, manufacturer: f.manufacturer.trim() || null,
      unit: f.unit.trim() || "pcs", store_location: f.store_location.trim() || null, min_qty: Number(f.min_qty) || 0, reorder_qty: f.reorder_qty ? Number(f.reorder_qty) : null,
      critical: f.critical, notes: f.notes.trim() || null, asset_ids: fits.map((a) => a.id) };
    try {
      onDone(part ? await patch<PartDetail>(`/api/spare-parts/${part.id}`, body)
        : await post<PartDetail>("/api/spare-parts", { ...body, site_id: f.site_id, code: f.code.trim(), opening_qty: f.opening_qty ? Number(f.opening_qty) : null }));
    } catch (e) { setErr(errorText(e, t)); setBusy(false); }
  };
  return (
    <Sheet title={part ? `${part.code} · ${t("sp.edit")}` : t("sp.add")} onClose={onClose} onSubmit={save}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button type="submit" variant="primary" busy={busy} disabled={!f.name_en.trim() || (!part && !f.code.trim())}>{t("common.save")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      {!part && sites.length > 1 && <div className="field"><label htmlFor="sp-site">{t("assets.filter.site")}</label>
        <select id="sp-site" className="select" value={f.site_id} onChange={(e) => set("site_id", e.target.value)}>{sites.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.name}</option>)}</select></div>}
      <div className="grid-2">
        {!part && <TextField label={t("common.code")} value={f.code} onChange={(v) => set("code", v.toUpperCase())} maxLength={40} dir="ltr" />}
        <TextField label={t("pmt.partNo")} value={f.part_no} onChange={(v) => set("part_no", v)} maxLength={80} dir="ltr" />
      </div>
      <TextField label={t("af.name_en")} value={f.name_en} onChange={(v) => set("name_en", v)} maxLength={200} />
      <TextField label={t("af.name_ar")} value={f.name_ar} onChange={(v) => set("name_ar", v)} maxLength={200} dir="rtl" />
      <div className="grid-2">
        <TextField label={t("sp.manufacturer")} value={f.manufacturer} onChange={(v) => set("manufacturer", v)} maxLength={120} />
        <TextField label={t("sp.col.location")} value={f.store_location} onChange={(v) => set("store_location", v)} maxLength={80} />
      </div>
      <div className="grid-3">
        <TextField label={t("pmt.unit")} value={f.unit} onChange={(v) => set("unit", v)} maxLength={20} />
        <TextField label={t("sp.col.min")} type="number" value={f.min_qty} onChange={(v) => set("min_qty", v)} />
        <TextField label={t("sp.reorderQty")} type="number" value={f.reorder_qty} onChange={(v) => set("reorder_qty", v)} />
      </div>
      {!part && <TextField label={t("sp.opening")} type="number" value={f.opening_qty} onChange={(v) => set("opening_qty", v)} />}
      <label className="row small" style={{ gap: 8 }}><Switch checked={f.critical} onChange={(v) => set("critical", v)} label={t("sp.critical")} /> {t("sp.criticalHint")}</label>
      <div className="field"><span className="field-label">{t("sp.fits")}</span>
        <div className="chip-row">{fits.map((a) => <button key={a.id} type="button" className="chip" onClick={() => setFits(fits.filter((x) => x.id !== a.id))}>{a.code} ×</button>)}</div>
        <input className="input" type="search" placeholder={t("sp.fitsFind")} value={assetQ} onChange={(e) => setAssetQ(e.target.value)} />
        {(hits.data?.items ?? []).filter((h) => h.site_id === (part?.site_id ?? f.site_id) && !fits.some((x) => x.id === h.id)).slice(0, 6).map((h) => (
          <button key={h.id} type="button" className="chip" onClick={() => { setFits([...fits, { id: h.id, code: h.code }]); setAssetQ(""); }}><LuPlus aria-hidden /> {h.code} · {h.name_en}</button>
        ))}
      </div>
      <div className="field"><label htmlFor="sp-notes">{t("sp.notes")}</label><textarea id="sp-notes" className="textarea" rows={2} maxLength={1000} value={f.notes} onChange={(e) => set("notes", e.target.value)} /></div>
    </Sheet>
  );
}

export function PartPage({ id }: { id: string }) {
  const { t, lang, dateTime, date } = useI18n();
  const toast = useToast();
  const d = useLoad(() => get<PartDetail>(`/api/spare-parts/${id}`), [id]);
  const [dlg, setDlg] = useState<null | "receive" | "count" | "edit">(null);
  const p = d.data;
  if (d.error) return <div className="panel"><LoadError error={d.error} onRetry={d.reload} /></div>;
  if (!p) return <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div>;
  const refLink = (m: Move) => m.ref_type === "work_order" ? `/maintenance/breakdowns/${m.ref_id}` : m.ref_type === "task" ? `/maintenance/tasks/${m.ref_id}` : null;
  return (
    <>
      <Link to="/maintenance/parts" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("sp.title")}</Link>
      <div className="page-head">
        <div className="titles">
          <div className="row wrap" style={{ gap: 8 }}><span className="mono-id cm-code">{p.code}</span>
            <Badge tone={TONE[p.state]} dot>{t(`sp.st.${p.state}` as StringKey)}</Badge>{p.critical && <Badge tone="danger">{t("sp.critical")}</Badge>}</div>
          <h1>{lang === "ar" && p.name_ar ? p.name_ar : p.name_en}</h1>
          <p className="small muted">{[p.part_no, p.manufacturer, p.store_location, p.site_code].filter(Boolean).join(" · ")}</p>
        </div>
        <div className="actions row wrap">
          {p.can_receive && <Button variant="primary" icon={<LuPackagePlus />} onClick={() => setDlg("receive")}>{t("sp.receive")}</Button>}
          {p.can_admin && <Button icon={<LuClipboardCheck />} onClick={() => setDlg("count")}>{t("sp.count")}</Button>}
          {p.can_admin && <Button icon={<LuPencil />} onClick={() => setDlg("edit")}>{t("sp.edit")}</Button>}
        </div>
      </div>
      <div className="cm-kpis panel" style={{ marginBottom: 14 }}>
        <div className="cm-kpi"><strong className={p.state !== "ok" ? `text-${p.state === "out" ? "danger" : "warn"}` : undefined}>{n(p.on_hand)} <small>{p.unit}</small></strong><span>{t("sp.col.onHand")}</span></div>
        <div className="cm-kpi"><strong>{n(p.min_qty)}</strong><span>{t("sp.col.min")}{p.reorder_qty ? ` · ${t("sp.reorder", { n: n(p.reorder_qty) })}` : ""}</span></div>
        <div className="cm-kpi"><strong>{n(p.forecast.qty)}</strong><span>{t("sp.col.need")}</span>{Number(p.shortfall_90d) > 0 && <span className="small text-danger">{t("sp.short", { n: n(p.shortfall_90d) })}</span>}</div>
        {p.unit_cost != null && <div className="cm-kpi"><strong>{(Number(p.unit_cost) * Number(p.on_hand)).toLocaleString()}</strong><span>{t("sp.value")}</span></div>}
      </div>
      <div className="cm-task-grid">
        <section className="panel">
          <div className="panel-head"><h3>{t("sp.ledger")}</h3><span className="small muted">{t("sp.ledgerLead")}</span></div>
          {p.movements.length === 0 ? <div className="panel-body small subtle">{t("sp.noMoves")}</div> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>{t("sp.m.date")}</th><th>{t("sp.m.kind")}</th><th className="num">{t("pmt.qty")}</th><th className="num">{t("sp.m.balance")}</th><th>{t("sp.m.ref")}</th><th>{t("sp.m.by")}</th></tr></thead>
                <tbody>{p.movements.map((m) => (
                  <tr key={m.id}>
                    <td className="small nowrap">{dateTime(m.created_at)}</td>
                    <td><Badge tone={m.kind === "issue" ? "warn" : m.kind === "adjust" ? undefined : "ok"}>{t(`sp.k_${m.kind}` as StringKey)}</Badge></td>
                    <td className={`num ${Number(m.qty) < 0 ? "text-danger" : "text-ok"}`}>{Number(m.qty) > 0 ? "+" : ""}{n(m.qty)}</td>
                    <td className="num">{n(m.balance_after)}</td>
                    <td className="small">{refLink(m) ? <Link to={refLink(m)!} className="mono-id">{m.ref_label}</Link> : m.ref_label}
                      {m.doc_no && <span className="mono-id">{m.doc_no}</span>}{m.reason && <div className="subtle">{m.reason}</div>}</td>
                    <td className="small">{m.user_name}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )}
        </section>
        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("sp.fits")}</h3></div>
            {p.assets.length === 0 ? <div className="panel-body small subtle">—</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>{p.assets.map((a) => <li key={a.id}><Link to={`/assets/${a.id}`} className="mono-id">{a.code}</Link> · {a.name_en}</li>)}</ul>)}
          </section>
          <section className="panel">
            <div className="panel-head"><h3>{t("sp.planned")}</h3></div>
            {p.forecast.tasks.length === 0 ? <div className="panel-body small subtle">{t("sp.noPlanned")}</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>{p.forecast.tasks.map((x) => (
                <li key={x.id}><Link to={`/maintenance/tasks/${x.id}`} className="mono-id">{x.number}</Link> · {x.asset_code} · {date(x.due_date)} · {n(x.qty)} {p.unit}</li>))}</ul>)}
          </section>
          {p.notes && <section className="panel"><div className="panel-body small">{p.notes}</div></section>}
        </aside>
      </div>
      {dlg === "receive" && <MoveDialog kind="receive" part={p} onClose={() => setDlg(null)} onDone={(x) => { d.setData(x); setDlg(null); toast(t("sp.received")); }} />}
      {dlg === "count" && <MoveDialog kind="count" part={p} onClose={() => setDlg(null)} onDone={(x) => { d.setData(x); setDlg(null); toast(t("sp.counted")); }} />}
      {dlg === "edit" && <PartSheet part={p} onClose={() => setDlg(null)} onDone={(x) => { d.setData(x); setDlg(null); toast(t("list.saved")); }} />}
    </>
  );
}

function MoveDialog({ kind, part, onClose, onDone }: { kind: "receive" | "count"; part: PartDetail; onClose: () => void; onDone: (p: PartDetail) => void }) {
  const { t } = useI18n();
  const [qty, setQty] = useState(kind === "receive" ? (part.reorder_qty != null ? n(part.reorder_qty) : "") : n(part.on_hand));
  const [doc, setDoc] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ok = kind === "receive" ? Number(qty) > 0 : qty !== "" && Number(qty) >= 0 && reason.trim().length >= 3 && Number(qty) !== Number(part.on_hand);
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      onDone(kind === "receive" ? await post<PartDetail>(`/api/spare-parts/${part.id}/receive`, { qty: Number(qty), doc_no: doc.trim() || null, notes: reason.trim() || null })
        : await post<PartDetail>(`/api/spare-parts/${part.id}/count`, { counted: Number(qty), reason: reason.trim() }));
    } catch (e) { setErr(errorText(e, t)); setBusy(false); }
  };
  return (
    <Dialog title={`${t(kind === "receive" ? "sp.receive" : "sp.count")} · ${part.code}`} onClose={onClose}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button variant="primary" busy={busy} disabled={!ok} onClick={go}>{t("common.save")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <TextField label={kind === "receive" ? `${t("sp.qtyReceived")} (${part.unit})` : `${t("sp.counted_")} (${part.unit})`} type="number" value={qty} onChange={setQty} />
      {kind === "count" && qty !== "" && <p className="small muted">{t("sp.countDiff", { books: n(part.on_hand), diff: (Number(qty) - Number(part.on_hand) > 0 ? "+" : "") + n(Number(qty) - Number(part.on_hand)) })}</p>}
      {kind === "receive" && <TextField label={t("sp.docNo")} value={doc} onChange={setDoc} maxLength={80} />}
      <TextField label={kind === "receive" ? t("sp.notes") : t("sign.reason")} value={reason} onChange={setReason} maxLength={300} />
    </Dialog>
  );
}
