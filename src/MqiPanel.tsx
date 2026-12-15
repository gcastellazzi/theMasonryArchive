import { Download, ExternalLink, Ruler } from 'lucide-react';
import type { MasonryRecord, Metric, MqiView } from './types';

const BASE = import.meta.env.BASE_URL;
const RAPIDMQI = 'https://gcastellazzi.github.io/rapidMQI/app/';

export const MQI_VIEW_NAMES: Record<MqiView, string> = {
  front: 'Front',
  thickness: 'Thickness',
  isometric: 'Isometric',
  unit: 'Single unit',
};
const VIEW_ORDER: MqiView[] = ['front', 'thickness', 'unit', 'isometric'];

/** Il rilievo rapidMQI del pannello, scritto da tools/export_rapidmqi.py a ogni /pubblica. */
export function surveyFile(panel: string): string {
  return `${BASE}rapidmqi/${encodeURIComponent(panel)}.json`;
}

/** rapidMQI apre solo rilievi dello stesso sito: l'indirizzo va dato assoluto. */
export function rapidmqiLink(panel: string): string {
  const file = new URL(surveyFile(panel), window.location.href).href;
  return `${RAPIDMQI}?survey=${encodeURIComponent(file)}`;
}

export function hasMetric(record: MasonryRecord): boolean {
  return Boolean(record.metric?.mmPerPx && record.metric.shapes?.length);
}

function centimetres(mm: number): string {
  if (mm >= 1000) return `${(mm / 1000).toFixed(2)} m`;
  const cm = mm / 10;
  return `${Number.isInteger(cm) ? cm.toFixed(0) : cm.toFixed(1)} cm`;
}

/** Riga di sintesi: «25 × 6 cm · 1 px = 1.9 mm». */
export function metricSummary(metric: Metric): string {
  const values = metric.shapes[0]?.measures.map((m) => centimetres(m.mm)) ?? [];
  const scale = `1 px = ${metric.mmPerPx.toFixed(metric.mmPerPx < 1 ? 2 : 1)} mm`;
  return [values.join(' × '), scale].filter(Boolean).join(' · ');
}

/** Piccoli segni sulle miniature: pannello MQI e misura. */
export function RecordBadges({ record }: { record: MasonryRecord }) {
  if (!record.mqi && !hasMetric(record)) return null;
  return (
    <em className="record-badges" aria-hidden="true">
      {record.mqi && <b title="Part of an MQI panel">🧱</b>}
      {hasMetric(record) && <b title="Measured">📏</b>}
    </em>
  );
}

/**
 * Il segno del contributore sopra la foto, con le quote. Le coordinate sono
 * frazioni della foto, quindi il disegno si adatta a qualsiasi derivata; il
 * riquadro ha le proporzioni dell'originale, le stesse dell'immagine mostrata.
 */
export function MetricOverlay({ metric }: { metric: Metric }) {
  const W = metric.imageWidth;
  const H = metric.imageHeight;
  const unit = Math.max(W, H);
  const stroke = unit / 220;
  const font = unit / 32;
  return (
    <svg
      className="pointer-events-none absolute inset-0 size-full"
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      aria-label="Measurements drawn by the contributor"
    >
      {metric.shapes.map((shape, index) => {
        const pts = shape.points.map(([x, y]) => [x * W, y * H] as [number, number]);
        const centre: [number, number] = [
          pts.reduce((sum, p) => sum + p[0], 0) / pts.length,
          pts.reduce((sum, p) => sum + p[1], 0) / pts.length,
        ];
        const labels: { at: [number, number]; text: string }[] = [];
        // Le quote stanno fuori dal segno: a meta' lato, spostate via dal centro
        // (per una retta, di lato rispetto alla retta).
        const mid = (a: [number, number], b: [number, number]): [number, number] => {
          const m: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
          let dx = m[0] - centre[0];
          let dy = m[1] - centre[1];
          if (Math.hypot(dx, dy) < 1e-6) [dx, dy] = [-(b[1] - a[1]), b[0] - a[0]];
          const n = Math.hypot(dx, dy) || 1;
          return [m[0] + (dx / n) * font * 0.9, m[1] + (dy / n) * font * 0.9];
        };
        const value = (label: string) => shape.measures.find((m) => m.label === label)?.mm;
        if (shape.type === 'line') {
          const length = value('length');
          if (length) labels.push({ at: mid(pts[0], pts[1]), text: centimetres(length) });
        } else if (pts.length === 4) {
          // La base e' la coppia di lati piu' orizzontale, come in tools/measure.py.
          const horizontal = Math.abs(pts[1][0] - pts[0][0]) >= Math.abs(pts[1][1] - pts[0][1]);
          const [base, side] = horizontal ? [[0, 1], [1, 2]] : [[1, 2], [0, 1]];
          const b = value('base');
          const h = value('height');
          if (b) labels.push({ at: mid(pts[base[0]], pts[base[1]]), text: centimetres(b) });
          if (h) labels.push({ at: mid(pts[side[0]], pts[side[1]]), text: centimetres(h) });
        }
        const path =
          shape.type === 'line'
            ? `M${pts[0].join(',')} L${pts[1].join(',')}`
            : `M${pts.map((p) => p.join(',')).join(' L')} Z`;
        return (
          <g key={index}>
            <path d={path} fill="none" stroke="black" strokeOpacity={0.55} strokeWidth={stroke * 2} />
            <path d={path} fill="none" stroke="#ffd400" strokeWidth={stroke} />
            {labels.map((label) => (
              <text
                key={label.text + label.at.join()}
                x={label.at[0]}
                y={label.at[1]}
                dominantBaseline="middle"
                fontSize={font}
                fontWeight={700}
                textAnchor="middle"
                fill="#ffd400"
                stroke="black"
                strokeWidth={font / 9}
                paintOrder="stroke"
              >
                {label.text}
              </text>
            ))}
          </g>
        );
      })}
    </svg>
  );
}

/** Scheda: misura, pannello MQI con le sue viste, apertura in rapidMQI. */
export function MqiSection({
  record,
  siblings,
  onOpen,
}: {
  record: MasonryRecord;
  siblings: MasonryRecord[];
  onOpen: (record: MasonryRecord) => void;
}) {
  const metric = hasMetric(record) ? record.metric! : null;
  const perspective = metric?.warnings?.find((w) => w.code === 'perspective');
  if (!metric && !record.mqi) return null;
  const panel = record.mqi?.panel;
  const views = [...siblings].sort(
    (a, b) =>
      VIEW_ORDER.indexOf(a.mqi!.view) - VIEW_ORDER.indexOf(b.mqi!.view) ||
      (a.capturedAt ?? '').localeCompare(b.capturedAt ?? ''),
  );
  return (
    <section className="mt-6 grid gap-3 rounded-md border p-3">
      {metric && (
        <p className="flex items-start gap-2 text-sm">
          <Ruler className="mt-0.5 size-4 shrink-0 text-primary" />
          <span>
            <span className="font-semibold">Measured photo.</span> {metricSummary(metric)}
            {perspective && (
              <span className="block text-muted-foreground">
                ⚠️ The two measured sides disagree by{' '}
                {Math.round((perspective.mismatch ?? 0) * 100)}%: the photo is probably not square
                to the wall, so the scale is approximate.
              </span>
            )}
          </span>
        </p>
      )}
      {panel && (
        <div className="grid gap-2">
          <p className="text-sm">
            <span className="font-semibold">🧱 MQI panel {panel}</span>
            <span className="text-muted-foreground">
              {' '}
              · this photo: {MQI_VIEW_NAMES[record.mqi!.view].toLowerCase()} view
            </span>
          </p>
          {views.length > 1 && (
            <div className="flex flex-wrap gap-2">
              {views.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  onClick={() => onOpen(item)}
                  disabled={item.id === record.id}
                  className="w-24 overflow-hidden rounded-md border text-left text-xs disabled:ring-2 disabled:ring-primary"
                  title={item.title}
                >
                  {/* eslint-disable-next-line next/no-img-element */}
                  <img src={`${BASE}${item.strip}`} alt={item.title} className="aspect-[4/3] w-full object-cover" />
                  <span className="block px-1.5 py-1">
                    {MQI_VIEW_NAMES[item.mqi!.view]}
                    {hasMetric(item) && ' 📏'}
                  </span>
                </button>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
            <a
              href={rapidmqiLink(panel)}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 font-semibold text-primary hover:underline"
            >
              Open in rapidMQI
              <ExternalLink className="size-3.5" />
            </a>
            <a
              href={surveyFile(panel)}
              download={`${panel}.json`}
              className="inline-flex items-center gap-1.5 font-semibold text-primary hover:underline"
            >
              Download the survey file
              <Download className="size-3.5" />
            </a>
          </div>
          <p className="text-xs text-muted-foreground">
            rapidMQI computes the Masonry Quality Index from these photographs: the views and the
            scale are already set, the seven parameters are yours to assess.
          </p>
        </div>
      )}
    </section>
  );
}
