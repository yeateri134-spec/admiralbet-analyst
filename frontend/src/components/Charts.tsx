import { useMemo, useRef, useState } from "react";

/* Charts follow one system: dark surface, validated categorical slots (series-1..3),
   2px lines, >=8px markers, recessive grid, crosshair/hover tooltips, legend for >=2 series
   plus direct end labels, and a table view available next to each chart. */

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];

type Pt = { x: number; y: number; label?: string };
export type Series = { name: string; points: Pt[] };

function ticks(min: number, max: number, n = 5): number[] {
  if (min === max) return [min];
  const span = max - min;
  const step0 = span / n;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || step0;
  const out: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

export function LineChart({ series, height = 240, yFmt = (v: number) => v.toFixed(2), xFmt = (v: number) => String(v),
  zeroLine = false, yLabel }: {
  series: Series[]; height?: number; yFmt?: (v: number) => string; xFmt?: (v: number) => string; zeroLine?: boolean; yLabel?: string;
}) {
  const W = 760, H = height, m = { l: 52, r: 90, t: 12, b: 28 };
  const ref = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ i: number; px: number } | null>(null);
  const all = series.flatMap((s) => s.points);
  const { xs, x0, x1, y0, y1 } = useMemo(() => {
    const xs = Array.from(new Set(all.map((p) => p.x))).sort((a, b) => a - b);
    let y0 = Math.min(...all.map((p) => p.y)), y1 = Math.max(...all.map((p) => p.y));
    if (zeroLine) { y0 = Math.min(y0, 0); y1 = Math.max(y1, 0); }
    const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.1 || 1;
    return { xs, x0: xs[0], x1: xs[xs.length - 1], y0: y0 - pad, y1: y1 + pad };
  }, [series]);
  if (!all.length) return <div className="muted tiny">No data to chart.</div>;
  const sx = (x: number) => m.l + (x1 === x0 ? 0.5 : (x - x0) / (x1 - x0)) * (W - m.l - m.r);
  const sy = (y: number) => m.t + (1 - (y - y0) / (y1 - y0)) * (H - m.t - m.b);
  const yt = ticks(y0, y1, 5);
  const xt = xs.length <= 6 ? xs : ticks(x0, x1, 6).filter((v) => v >= x0 && v <= x1);
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const vx = ((e.clientX - r.left) / r.width) * W;
    let best = 0;
    xs.forEach((x, i) => { if (Math.abs(sx(x) - vx) < Math.abs(sx(xs[best]) - vx)) best = i; });
    setHover({ i: best, px: (sx(xs[best]) / W) * r.width });
  };
  const hx = hover ? xs[hover.i] : null;
  return (
    <div className="chart" ref={ref} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      {series.length >= 2 && (
        <div className="legend">{series.map((s, i) => (
          <span key={s.name}><span className="sw" style={{ background: SERIES[i % 3] }} />{s.name}</span>))}</div>
      )}
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={yLabel || "line chart"}>
        {yt.map((v) => (
          <g key={v}>
            <line className="gridline" x1={m.l} x2={W - m.r} y1={sy(v)} y2={sy(v)} />
            <text className="tick" x={m.l - 8} y={sy(v) + 4} textAnchor="end">{yFmt(v)}</text>
          </g>
        ))}
        {zeroLine && <line className="baseline" x1={m.l} x2={W - m.r} y1={sy(0)} y2={sy(0)} />}
        {xt.map((v) => (
          <text key={v} className="tick" x={sx(v)} y={H - 8} textAnchor="middle">{xFmt(v)}</text>
        ))}
        {series.map((s, i) => {
          const pts = [...s.points].sort((a, b) => a.x - b.x);
          const d = pts.map((p, k) => `${k ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join("");
          const last = pts[pts.length - 1];
          return (
            <g key={s.name}>
              <path d={d} fill="none" stroke={SERIES[i % 3]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              {pts.length <= 12 && pts.map((p, k) => (
                <circle key={k} cx={sx(p.x)} cy={sy(p.y)} r={4} fill={SERIES[i % 3]} stroke="var(--surface-1)" strokeWidth={2} />))}
              <text className="dlabel" x={sx(last.x) + 8} y={sy(last.y) + 4}>{s.name}</text>
            </g>
          );
        })}
        {hx !== null && <line x1={sx(hx)} x2={sx(hx)} y1={m.t} y2={H - m.b} stroke="var(--axis)" strokeDasharray="3 3" />}
      </svg>
      {hover && hx !== null && (
        <div className="tooltip" style={{ left: Math.min(hover.px + 12, (ref.current?.clientWidth || 600) - 180), top: 24 }}>
          <div className="t">{xFmt(hx)}</div>
          {series.map((s, i) => {
            const p = s.points.find((q) => q.x === hx);
            return p ? (
              <div key={s.name}><span className="sw" style={{ display: "inline-block", width: 10, height: 3, background: SERIES[i % 3], marginRight: 6, verticalAlign: "middle" }} />
                {s.name}: <b>{yFmt(p.y)}</b>{p.label ? <span className="muted"> · {p.label}</span> : null}</div>
            ) : null;
          })}
        </div>
      )}
    </div>
  );
}

/** Reliability diagram: predicted probability (x) vs observed frequency (y); dot area ~ n. */
export function ReliabilityChart({ table, height = 260 }: { table: { mean_pred: number; observed: number; n: number; bin_lo: number; bin_hi: number }[]; height?: number }) {
  const W = 420, H = height, m = { l: 44, r: 14, t: 10, b: 34 };
  const [hi, setHi] = useState<number | null>(null);
  const MIN_BIN_N = 20;   // tiny bins are pure noise; they stay in the table view
  const all = table || [];
  table = all.filter((t) => t.n >= MIN_BIN_N);
  const hidden = all.length - table.length;
  if (!table.length) return <div className="muted tiny">No calibration data.</div>;
  const sx = (v: number) => m.l + v * (W - m.l - m.r);
  const sy = (v: number) => m.t + (1 - v) * (H - m.t - m.b);
  const maxN = Math.max(...table.map((t) => t.n));
  const tk = [0, 0.2, 0.4, 0.6, 0.8, 1];
  const h = hi !== null ? table[hi] : null;
  return (
    <div className="chart" style={{ maxWidth: 460 }}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="calibration reliability diagram">
        {tk.map((v) => (
          <g key={v}>
            <line className="gridline" x1={m.l} x2={W - m.r} y1={sy(v)} y2={sy(v)} />
            <text className="tick" x={m.l - 6} y={sy(v) + 4} textAnchor="end">{Math.round(v * 100)}%</text>
            <text className="tick" x={sx(v)} y={H - 16} textAnchor="middle">{Math.round(v * 100)}%</text>
          </g>
        ))}
        <text className="tick" x={(W + m.l) / 2} y={H - 2} textAnchor="middle">predicted probability</text>
        <line x1={sx(0)} y1={sy(0)} x2={sx(1)} y2={sy(1)} stroke="var(--axis)" strokeDasharray="4 4" />
        <text className="tick" x={sx(0.72)} y={sy(0.8)} transform={`rotate(-${Math.atan((H - m.t - m.b) / (W - m.l - m.r)) * 57.3} ${sx(0.72)} ${sy(0.8)})`}>perfect calibration</text>
        <path d={table.map((t, i) => `${i ? "L" : "M"}${sx(t.mean_pred)},${sy(t.observed)}`).join("")} fill="none" stroke="var(--series-1)" strokeWidth={2} />
        {table.map((t, i) => (
          <g key={i} onMouseEnter={() => setHi(i)} onMouseLeave={() => setHi(null)}>
            <circle cx={sx(t.mean_pred)} cy={sy(t.observed)} r={14} fill="transparent" />
            <circle cx={sx(t.mean_pred)} cy={sy(t.observed)} r={4 + 6 * Math.sqrt(t.n / maxN)} fill="var(--series-1)" stroke="var(--surface-1)" strokeWidth={2} />
          </g>
        ))}
      </svg>
      {hidden > 0 && <div className="tiny muted">{hidden} bin{hidden > 1 ? "s" : ""} with n &lt; {MIN_BIN_N} not plotted (see table view).</div>}
      {h && (
        <div className="tooltip" style={{ left: `${(sx(h.mean_pred) / W) * 100}%`, top: 8 }}>
          <div className="t">bin {Math.round(h.bin_lo * 100)}–{Math.round(h.bin_hi * 100)}%</div>
          predicted <b>{(h.mean_pred * 100).toFixed(1)}%</b> · observed <b>{(h.observed * 100).toFixed(1)}%</b> · n={h.n}
        </div>
      )}
    </div>
  );
}

/** Horizontal bars for a single measure (e.g. log loss per model; lower is better). */
export function BarCompare({ rows, fmt = (v: number) => v.toFixed(4), note }: {
  rows: { name: string; value: number; kind?: "model" | "market"; chosen?: boolean }[]; fmt?: (v: number) => string; note?: string;
}) {
  const [hi, setHi] = useState<number | null>(null);
  if (!rows.length) return null;
  const vals = rows.map((r) => r.value);
  const lo = Math.min(...vals), hiV = Math.max(...vals);
  const pad = (hiV - lo) * 0.6 || 0.01;
  const base = lo - pad;
  return (
    <div className="chart">
      {note && <div className="tiny muted" style={{ marginBottom: 8 }}>{note}</div>}
      {rows.map((r, i) => {
        const w = ((r.value - base) / (hiV - base)) * 100;
        return (
          <div key={r.name} className="row" style={{ flexWrap: "nowrap", marginBottom: 6, position: "relative" }}
            onMouseEnter={() => setHi(i)} onMouseLeave={() => setHi(null)}>
            <div style={{ width: 190, fontSize: 12 }} className={r.kind === "market" ? "muted" : ""}>
              {r.name}{r.chosen ? " ✓" : ""}{r.kind === "market" ? " (market)" : ""}
            </div>
            <div style={{ flex: 1, background: "var(--surface-2)", borderRadius: 4, height: 14 }}>
              <div style={{ width: `${w}%`, height: 14, borderRadius: "0 4px 4px 0",
                background: r.kind === "market" ? "var(--axis)" : "var(--series-1)", opacity: hi === null || hi === i ? 1 : 0.6 }} />
            </div>
            <div className="tiny" style={{ width: 70, textAlign: "right", fontVariantNumeric: "tabular-nums" }}>{fmt(r.value)}</div>
          </div>
        );
      })}
      <div className="tiny muted">Axis does not start at zero: differences are small but meaningful in log loss.</div>
    </div>
  );
}
