import {
  CartesianGrid,
  ErrorBar,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { bandName } from "../lib/rubinWording";

const DAY_MS = 86400000;
const HEIGHT = 300;
const TOP = 12;
const AXIS_HEIGHT = 32;
const LABEL_GAP = 24;
const INK = "rgba(255,255,255,0.75)";

// Each filter has its own colour and its own shape, blue to infrared. Red and
// green are close for some colour-blind readers, so the shape is not optional.
export const BANDS = {
  u: { color: "#a24be0", shape: "triangle-down" },
  g: { color: "#2fbf71", shape: "triangle-up" },
  r: { color: "#ff8f85", shape: "square" },
  i: { color: "#ffd166", shape: "circle" },
  z: { color: "#8ea2ff", shape: "diamond" },
  y: { color: "#f4f6ff", shape: "cross" },
};
const OTHER_BAND = { color: "#adb5bd", shape: "bar" };
const bandStyle = (band) => BANDS[band] ?? OTHER_BAND;

const SHAPES = {
  "triangle-down": "M-6,-5 H6 L0,6 Z",
  "triangle-up": "M-6,5 H6 L0,-6 Z",
  square: "M-5,-5 H5 V5 H-5 Z",
  circle: "M-5.5,0 A5.5,5.5 0 1 0 5.5,0 A5.5,5.5 0 1 0 -5.5,0 Z",
  diamond: "M0,-7 L7,0 L0,7 L-7,0 Z",
  cross: "M-2,-6 H2 V-2 H6 V2 H2 V6 H-2 V2 H-6 V-2 H-2 Z",
  bar: "M-6,-2 H6 V2 H-6 Z",
};

function Marker({ band, cx = 0, cy = 0 }) {
  const { color, shape } = bandStyle(band);
  return (
    <path
      d={SHAPES[shape]}
      transform={`translate(${cx},${cy})`}
      fill={color}
      stroke="#111d38"
      data-band={band}
      data-shape={shape}
    />
  );
}

function BandLabel({ band }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm text-white/85">
      <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true">
        <Marker band={band} />
      </svg>
      {bandName(band)}
    </span>
  );
}

function niceStep(span, count) {
  const rough = span / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 5, 10].find((m) => m * power >= rough) * power;
}

/** Vertical range and ticks. Zero is included as soon as any value is negative. */
export function fluxAxis(points) {
  let low = Math.min(...points.map((p) => p.flux_ujy - p.flux_err_ujy));
  let high = Math.max(...points.map((p) => p.flux_ujy + p.flux_err_ujy));
  const hasNegative = points.some((p) => p.flux_ujy < 0);
  if (hasNegative) {
    low = Math.min(low, 0);
    high = Math.max(high, 0);
  }
  const step = niceStep(high - low, 4);
  const min = Math.floor(low / step) * step;
  const max = Math.ceil(high / step) * step;
  const ticks = [];
  for (let i = Math.round(min / step); i <= Math.round(max / step); i += 1) {
    ticks.push(Number((i * step).toPrecision(12)));
  }
  return { min: ticks[0], max: ticks.at(-1), ticks, hasNegative };
}

function timeAxis(points) {
  const first = Date.parse(points[0].time);
  const last = Date.parse(points.at(-1).time);
  const pad = Math.max((last - first) * 0.03, DAY_MS / 2);
  const step = Math.max(1, Math.ceil((last - first) / DAY_MS / 4)) * DAY_MS;
  const ticks = [];
  for (let t = Math.ceil((first - pad) / DAY_MS) * DAY_MS; t <= last + pad; t += step) ticks.push(t);
  return { domain: [first - pad, last + pad], ticks, long: last - first > 300 * DAY_MS };
}

/** Where to write each filter's name: beside its last point, never overlapping. */
function labelPositions(series, { min, max }) {
  const plot = HEIGHT - TOP - AXIS_HEIGHT;
  const labels = series
    .map(({ band, points }) => ({
      band, y: TOP + ((max - points.at(-1).flux_ujy) / (max - min)) * plot,
    }))
    .sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i += 1) {
    labels[i].y = Math.max(labels[i].y, labels[i - 1].y + LABEL_GAP);
  }
  let limit = TOP + plot;
  for (let i = labels.length - 1; i >= 0; i -= 1) {
    labels[i].y = Math.min(labels[i].y, limit);
    limit = labels[i].y - LABEL_GAP;
  }
  return labels;
}

function PointTooltip({ active, payload }) {
  const point = payload?.[0]?.payload;
  if (!active || !point) return null;
  return (
    <div className="rounded-md border border-white/20 bg-[#0b1529] px-3 py-2 text-sm text-white/85">
      <p>{bandName(point.band)}</p>
      <p>
        {point.flux_ujy.toFixed(2)} ± {point.flux_err_ujy.toFixed(2)} microjanskys
      </p>
      <p>
        {new Date(point.x).toLocaleString("en-US", {
          timeZone: "UTC", month: "short", day: "numeric", year: "numeric",
          hour: "2-digit", minute: "2-digit", hourCycle: "h23",
        })}{" "}
        UTC
      </p>
    </div>
  );
}

/** Flux against date for two or more comparable sightings, oldest first. */
export default function RubinBrightnessChart({ points, summary }) {
  const known = Object.keys(BANDS);
  const order = (band) => (known.includes(band) ? known.indexOf(band) : known.length);
  const series = [...new Set(points.map((p) => p.band))]
    .sort((a, b) => order(a) - order(b))
    .map((band) => ({
      band,
      points: points.filter((p) => p.band === band).map((p) => ({ ...p, x: Date.parse(p.time) })),
    }));
  const flux = fluxAxis(points);
  const time = timeAxis(points);
  const tick = { fill: INK, fontSize: 14 };

  return (
    <div>
      <p className="sr-only">{summary}</p>
      <div aria-hidden="true">
        <div className="flex flex-wrap gap-x-4 gap-y-1 pb-3 sm:hidden">
          {series.map(({ band }) => <BandLabel key={band} band={band} />)}
        </div>
        <div className="flex">
          <div className="min-w-0 flex-1" style={{ height: HEIGHT }}>
            <ResponsiveContainer width="100%" height={HEIGHT}>
              <ScatterChart
                margin={{ top: TOP, right: 12, bottom: 0, left: 0 }}
                accessibilityLayer={false}
              >
                <CartesianGrid vertical={false} stroke="rgba(255,255,255,0.12)" />
                <XAxis
                  dataKey="x"
                  type="number"
                  domain={time.domain}
                  ticks={time.ticks}
                  height={AXIS_HEIGHT}
                  minTickGap={16}
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickMargin={10}
                  tickFormatter={(t) =>
                    new Date(t).toLocaleDateString("en-US", {
                      timeZone: "UTC", month: "short",
                      ...(time.long ? { year: "numeric" } : { day: "numeric" }),
                    })
                  }
                />
                <YAxis
                  dataKey="flux_ujy"
                  type="number"
                  domain={[flux.min, flux.max]}
                  ticks={flux.ticks}
                  width={48}
                  tick={tick}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v) => v.toLocaleString("en-US")}
                />
                {flux.hasNegative && (
                  <ReferenceLine y={0} stroke="rgba(255,255,255,0.7)" strokeWidth={1.5} />
                )}
                <Tooltip content={<PointTooltip />} cursor={false} isAnimationActive={false} />
                {series.map(({ band, points: own }) => (
                  <Scatter
                    key={band}
                    name={bandName(band)}
                    data={own}
                    shape={<Marker band={band} />}
                    isAnimationActive={false}
                  >
                    <ErrorBar
                      dataKey="flux_err_ujy"
                      direction="y"
                      width={0}
                      strokeWidth={1.5}
                      stroke={bandStyle(band).color}
                      isAnimationActive={false}
                    />
                  </Scatter>
                ))}
              </ScatterChart>
            </ResponsiveContainer>
          </div>
          <div className="relative hidden w-32 shrink-0 sm:block">
            {labelPositions(series, flux).map(({ band, y }) => (
              <span key={band} className="absolute left-1 -translate-y-1/2" style={{ top: y }}>
                <BandLabel band={band} />
              </span>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
