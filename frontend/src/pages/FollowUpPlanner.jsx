/**
 * Transient Follow-Up Planner (/followup)
 *
 * Shows what Rubin Scout checked for a sky position: objects in its own
 * database, the SIMBAD cross-match, GW events from the previous 30 days, and
 * observatory visibility, all via GET /api/ilmt/followup. It gives no verdict.
 */
import { useState, useEffect, useMemo, useRef } from "react";
import { Target, Search, Eye, EyeOff, Moon, ExternalLink, Copy, Check } from "lucide-react";
import ClassBadge from "../components/ClassBadge";
import { getObservatories, getIlmtFollowup, ilmtFollowupPath } from "../lib/api";
import { formatUTC } from "../lib/cosmos";
import { simbadTypeLabel } from "../lib/simbad";
import { hasRealScore, isTnsClassified, sourceKey } from "../lib/scores";

// Render backend URL used in the curl command so researchers
// can copy-paste it into their own scripts outside the browser.
const API_BASE =
  import.meta.env.VITE_API_URL || "https://rubin-scout-api.onrender.com";

// "22 Dec 13:25 UTC": a night spans two dates, so the time alone is ambiguous
function formatDateTimeUTC(iso) {
  return `${new Date(iso).toUTCString().slice(5, 11)} ${formatUTC(iso)}`;
}

// "02 Nov 2026" in UTC, like the MJD it is compared with. A local time zone
// would show a TNS discovery stored as midnight UTC on the day before.
function formatDateUTC(iso) {
  return iso ? new Date(iso).toUTCString().slice(5, 16) : "not stored";
}

const ILMT_KEY = "devasthal";
const ILMT_NOTE =
  "The ILMT cannot point: it only sees a strip about 22 arcminutes wide that passes overhead, near declination +29.4°. \u201cAbove 30°\u201d does not mean the ILMT can observe the target.";

// Sentinel value for the "custom coordinates" observatory option
const CUSTOM_KEY = "custom";

// Stable reference — avoids reallocating the array on every render
const SKELETON_ITEMS = [0, 1, 2, 3];

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function Tag({ color, label }) {
  const palettes = {
    blue: "bg-blue-500/15 border-blue-500/25 text-blue-300",
    green: "bg-green-500/15 border-green-500/25 text-green-300",
    purple: "bg-purple-500/15 border-purple-500/25 text-purple-300",
    gray: "bg-white/[0.06] border-white/[0.1] text-white/40",
  };
  return (
    <span
      className={`inline-block text-[10px] px-1.5 py-0.5 rounded border ${palettes[color] ?? palettes.gray}`}
    >
      {label}
    </span>
  );
}

function SourceLink({ href, children }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline hover:text-white/60 transition-colors"
    >
      {children}
    </a>
  );
}

function AlerceSearchLink() {
  return <SourceLink href="https://alerce.online">ALeRCE</SourceLink>;
}

function tnsStatus(obj) {
  if (!isTnsClassified(obj)) return "not yet classified";
  // A TNS type outside our own class list is not in the badge, so name it here
  return obj.classification ? "classified" : `classified (${obj.sub_classification})`;
}

// The stored spelling varies by writer ("alerce", "ALeRCE")
const SOURCE_LABELS = { alerce: "ALeRCE", tns: "TNS" };

function DatabaseCard({ matches, truncated, radiusArcsec }) {
  if (matches.length === 0) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-white/50">
          No TNS or ALeRCE object stored within {radiusArcsec}&Prime; of this
          position. ZTF was not queried.
        </p>
        <p className="text-xs text-white/40">
          Rubin Scout stores a limited selection of TNS and ALeRCE objects, so
          this does not mean the position is empty or was never detected. For
          ZTF coverage, search <AlerceSearchLink /> directly. CHIME/FRB bursts
          are not listed: their positions are only known to arcminutes.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {truncated && (
        <p className="text-xs text-orange-300/80">
          More than {matches.length} objects are stored within {radiusArcsec}&Prime;.
          Only the nearest {matches.length} are shown.
        </p>
      )}
      {matches.map((obj) => {
        const source = sourceKey(obj);
        const isTns = source === "tns";
        return (
          <div
            key={obj.oid}
            className="pb-3 border-b border-white/[0.05] last:border-0 last:pb-0 space-y-1.5"
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <ClassBadge
                classification={obj.classification}
                probability={hasRealScore(obj) ? obj.classification_probability : null}
              />
              {/* TNS has no classifier score, only a type or none */}
              {isTns && <Tag color="gray" label={tnsStatus(obj)} />}
              <Tag
                color="gray"
                label={`Source: ${SOURCE_LABELS[source] ?? (obj.broker_source || "not recorded")}`}
              />
              {obj.pre_existing && (
                <Tag color="blue" label="first stored detection is before your date" />
              )}
              {obj.new_activity && (
                <Tag color="green" label="last stored detection is after your date" />
              )}
            </div>

            {/* Metadata */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-white/35">
              <span className="font-mono">{obj.oid}</span>
              {/* TNS rows carry a placeholder count of 1 */}
              {!isTns && (
                <>
                  <span>·</span>
                  <span>{obj.n_detections} detections stored</span>
                </>
              )}
              <span>·</span>
              <span>{obj.distance_arcsec}&Prime; away</span>
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-white/35">
              {isTns ? (
                <span>Discovered: {formatDateUTC(obj.first_detection)} (the only date stored)</span>
              ) : (
                <>
                  <span>First stored: {formatDateUTC(obj.first_detection)}</span>
                  <span>·</span>
                  <span>Last stored: {formatDateUTC(obj.last_detection)}</span>
                </>
              )}
            </div>

            {obj.alerce_url && (
              <a
                href={obj.alerce_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-[11px] text-cosmos-400/60 hover:text-cosmos-400 transition-colors"
              >
                View on ALeRCE <ExternalLink className="w-2.5 h-2.5" />
              </a>
            )}
          </div>
        );
      })}

      <p className="text-[11px] text-white/40 pt-1 leading-relaxed">
        The date tags compare the first and last detections stored here with the
        date you entered. A missing tag does not mean the source was quiet:
        Rubin Scout may not have the detection. ZTF was not queried; for its
        coverage, search <AlerceSearchLink /> directly. CHIME/FRB bursts are not
        listed.
      </p>
    </div>
  );
}

function SimbadCard({ simbad, status, message, host, radiusArcsec }) {
  if (!simbad || !simbad.name) {
    // Only an explicit "no_match" means SIMBAD was asked and had nothing.
    if (status !== "no_match") {
      return (
        <p className="text-sm text-orange-300/80">
          {message || "SIMBAD unavailable, not checked"}
        </p>
      );
    }
    return (
      <p className="text-sm text-white/40">
        No known catalog object within {radiusArcsec}&Prime;.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-x-4 gap-y-2.5">
        <div>
          <p className="text-[10px] text-white/25 uppercase tracking-wider mb-0.5">Name</p>
          <p className="text-sm text-white/80 font-mono break-all">{simbad.name}</p>
        </div>
        <div>
          <p className="text-[10px] text-white/25 uppercase tracking-wider mb-0.5">Object type</p>
          <p className="text-sm text-white/70">
            {simbad.type
              ? simbadTypeLabel(simbad.type, simbad.type_description)
              : "Not given by SIMBAD"}
          </p>
        </div>
        <div>
          <p className="text-[10px] text-white/25 uppercase tracking-wider mb-0.5">Separation</p>
          <p className="text-sm text-white/70">
            {simbad.distance_arcsec != null
              ? `${simbad.distance_arcsec.toFixed(2)}"`
              : "—"}
          </p>
        </div>
      </div>

      <p className="text-[11px] text-white/40">
        Nearest object within {radiusArcsec}&Prime;.
      </p>

      {host && (
        <a
          href={`https://${host}/simbad/sim-id?Ident=${encodeURIComponent(simbad.name)}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-[11px] text-cosmos-400/60 hover:text-cosmos-400 transition-colors"
        >
          View in SIMBAD <ExternalLink className="w-2.5 h-2.5" />
        </a>
      )}
    </div>
  );
}

// From a stored list, not from SIMBAD, so it has its own card
function IauStarCard({ star }) {
  return (
    <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5">
      <h3 className="text-[11px] font-medium text-white/40 uppercase tracking-wider mb-2 flex items-center gap-2">
        <span>⭐</span>
        IAU star name
      </h3>
      <p className="text-sm text-white/80">
        {star.name}, {star.distance_arcsec.toFixed(1)} arcsec away
      </p>
      <p className="text-[11px] text-white/40 mt-2 leading-relaxed">
        The nearest star in a stored list of 451 IAU star names, compared by
        position only. This is not a SIMBAD result.
      </p>
    </div>
  );
}

const MERGER_TYPES = {
  BBH: "two black holes merging",
  NSBH: "a black hole and a neutron star merging",
  BNS: "two neutron stars merging",
};

function mergerLabel(code) {
  return MERGER_TYPES[code] ? `${MERGER_TYPES[code]} (${code})` : code;
}

function GWEventRow({ ev, matched }) {
  // Set from the component masses when the event is ingested, not by a classifier
  const cls =
    ev.classification && typeof ev.classification === "object"
      ? Object.entries(ev.classification).sort((a, b) => b[1] - a[1])[0]
      : null;

  return (
    <div className="pb-3 border-b border-white/[0.05] last:border-0 last:pb-0 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-mono text-white/80">{ev.superevent_id}</span>
        {matched && <Tag color="purple" label="position matched" />}
      </div>

      <p className="text-[11px] text-white/35">
        {ev.event_time ? new Date(ev.event_time).toUTCString().slice(0, 25) : "—"}
      </p>

      {cls ? (
        <p className="text-[11px] text-white/30">
          Type inferred from the measured masses:{" "}
          <span className="text-white/50">{mergerLabel(cls[0])}</span>
        </p>
      ) : (
        ev.classification &&
        typeof ev.classification === "object" && (
          // Empty classification: no mass measurement, so no type.
          <p className="text-[11px] text-white/30">Type not measured</p>
        )
      )}

      {ev.separation_deg != null && (
        <p className="text-[11px] text-white/25">
          {ev.separation_deg}° from centroid &mdash; 90% region radius:{" "}
          {ev.credible_radius_deg}°
        </p>
      )}
    </div>
  );
}

function GWCard({ coincidences, notCompared }) {
  const matched = coincidences ?? [];
  const unchecked = notCompared ?? [];

  return (
    <div className="space-y-4">
      {matched.length > 0 ? (
        <div className="space-y-3">
          {matched.map((ev) => (
            <GWEventRow key={ev.superevent_id} ev={ev} matched />
          ))}
        </div>
      ) : (
        <p className="text-sm text-white/40">
          No GW event in the 30 days before this observation has a known sky
          region containing this position.
        </p>
      )}

      {unchecked.length > 0 && (
        <div className="space-y-3">
          <p className="text-[11px] text-white/40 leading-relaxed">
            Not compared: these events happened in the previous 30 days, but
            they have no sky map in Rubin Scout, so nothing is known here about
            whether they match this position.
          </p>
          {unchecked.map((ev) => (
            <GWEventRow key={ev.superevent_id} ev={ev} matched={false} />
          ))}
        </div>
      )}
    </div>
  );
}

function VisibilityResultCard({ vis, isIlmtSite }) {
  if (!vis) {
    return <p className="text-sm text-white/40">Visibility data unavailable.</p>;
  }

  const { observable } = vis;
  const hasDarkness = Boolean(vis.dark_start);

  return (
    <div className="space-y-3">
      {/* Observable badge — same style as VisibilityCard.jsx */}
      <div
        className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-sm font-medium"
        style={{
          background: observable ? "#51cf6620" : "#ff6b6b20",
          color: observable ? "#51cf66" : "#ff6b6b",
          border: `1px solid ${observable ? "#51cf6640" : "#ff6b6b40"}`,
        }}
      >
        {observable ? (
          <Eye className="w-3.5 h-3.5" />
        ) : (
          <EyeOff className="w-3.5 h-3.5" />
        )}
        {observable
          ? "Above 30° in darkness for 1 hr or more"
          : hasDarkness
            ? "Not above 30° in darkness for 1 hr"
            : "No astronomical darkness this night"}
      </div>

      {isIlmtSite && <p className="text-xs text-orange-300/80">{ILMT_NOTE}</p>}

      {/* Key metrics grid */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
        <div>
          <p className="text-white/25 uppercase tracking-wider text-[10px] mb-0.5">
            Peak altitude in darkness
          </p>
          <p className="text-white/65">
            {vis.max_altitude != null ? `${vis.max_altitude}°` : "—"}
          </p>
        </div>
        <div>
          <p className="text-white/25 uppercase tracking-wider text-[10px] mb-0.5">
            Hours above 30° in darkness
          </p>
          <p className="text-white/65">{vis.observable_hours ?? "—"} hr</p>
        </div>
        <div>
          <p className="text-white/25 uppercase tracking-wider text-[10px] mb-0.5">
            Dark window
          </p>
          <p className="text-white/65">
            {hasDarkness ? (
              <>
                {formatDateTimeUTC(vis.dark_start)} &ndash;{" "}
                {formatDateTimeUTC(vis.dark_end)}
              </>
            ) : (
              "None"
            )}
          </p>
        </div>
        {vis.moon_separation != null && (
          <div>
            <p className="text-white/25 uppercase tracking-wider text-[10px] mb-0.5">
              Moon separation
            </p>
            <div className="flex items-center gap-1 text-white/65">
              <Moon className="w-3 h-3 text-yellow-400/50" />
              {vis.moon_separation}°
            </div>
          </div>
        )}
      </div>

      <p className="text-[11px] text-white/40 leading-relaxed">
        For the night in progress when the query was run, otherwise the next
        one, not for the date you entered. Weather and telescope limits are not
        checked.
      </p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

const INPUT_CLS =
  "w-full bg-white/[0.05] border border-white/[0.1] rounded-lg px-3 py-2 text-sm text-white/80 placeholder-white/20 focus:outline-none focus:border-cosmos-500/50 transition-colors";
const LABEL_CLS = "block text-[11px] text-white/35 uppercase tracking-wider mb-1.5";

export default function FollowUpPlanner() {
  const [presets, setPresets] = useState({});
  const [form, setForm] = useState({
    ra: "",
    dec: "",
    mjd: "",
    radius_arcsec: "5.0",
    observatory_key: "devasthal",
    obs_lat: "",
    obs_lon: "",
    obs_elevation: "0",
  });
  const [result, setResult] = useState(null);
  // The parameters that produced `result`; the form may have been edited since
  const [resultParams, setResultParams] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);

  // Load observatory presets on mount
  useEffect(() => {
    getObservatories()
      .then((res) => setPresets(res.observatories || {}))
      .catch(() => {}); // silently degrade; presets are optional
  }, []);

  const isCustom = form.observatory_key === CUSTOM_KEY;

  function updateForm(field, val) {
    setForm((prev) => ({ ...prev, [field]: val }));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const params = {
        ra: parseFloat(form.ra),
        dec: parseFloat(form.dec),
        mjd: parseFloat(form.mjd),
        radiusArcsec: parseFloat(form.radius_arcsec) || 5.0,
        observatoryKey: form.observatory_key,
      };
      if (isCustom) {
        params.obsLat = parseFloat(form.obs_lat);
        params.obsLon = parseFloat(form.obs_lon);
        params.obsElevation = parseFloat(form.obs_elevation) || 0;
      }
      const res = await getIlmtFollowup(params);
      setResult(res);
      setResultParams(params);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  const curlUrl = useMemo(
    () => (resultParams ? `${API_BASE}/api${ilmtFollowupPath(resultParams)}` : ""),
    [resultParams]
  );

  // Store the timeout ID so we can cancel it if the component unmounts early
  const copiedTimerRef = useRef(null);
  function copyCmd() {
    navigator.clipboard.writeText(`curl "${curlUrl}"`).catch(() => {});
    setCopied(true);
    clearTimeout(copiedTimerRef.current);
    copiedTimerRef.current = setTimeout(() => setCopied(false), 2000);
  }
  useEffect(() => () => clearTimeout(copiedTimerRef.current), []);

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      {/* Page header */}
      <div className="flex items-start gap-3">
        <Target className="w-5 h-5 text-cosmos-400 mt-1 shrink-0" />
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">
            Transient Follow-Up Planner
          </h1>
          <p className="text-sm text-white/40 mt-0.5 leading-relaxed">
            Shows what Rubin Scout has on a sky position: objects in its own
            database, the SIMBAD cross-match, LIGO/Virgo/KAGRA events from the
            previous 30 days, and visibility from your observatory. It does not
            recommend whether to observe. The default site is Devasthal, India,
            home of the International Liquid Mirror Telescope (ILMT).
          </p>
        </div>
      </div>

      {/* ------------------------------------------------------------------ */}
      {/* Query form                                                           */}
      {/* ------------------------------------------------------------------ */}
      <form
        onSubmit={handleSubmit}
        className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5 space-y-5"
      >
        {/* Coordinate + epoch row */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <div>
            <label className={LABEL_CLS}>Right Ascension (°)</label>
            <input
              type="number"
              min="0"
              max="360"
              step="any"
              placeholder="83.82"
              value={form.ra}
              onChange={(e) => updateForm("ra", e.target.value)}
              required
              className={INPUT_CLS}
            />
          </div>
          <div>
            <label className={LABEL_CLS}>Declination (°)</label>
            <input
              type="number"
              min="-90"
              max="90"
              step="any"
              placeholder="22.01"
              value={form.dec}
              onChange={(e) => updateForm("dec", e.target.value)}
              required
              className={INPUT_CLS}
            />
          </div>
          <div>
            <label className={LABEL_CLS}>
              MJD{" "}
              <span className="text-white/20 normal-case font-normal tracking-normal">
                (observation epoch)
              </span>
            </label>
            <input
              type="number"
              min="40000"
              max="80000"
              step="any"
              placeholder="60300"
              value={form.mjd}
              onChange={(e) => updateForm("mjd", e.target.value)}
              required
              className={INPUT_CLS}
            />
          </div>
          <div>
            <label className={LABEL_CLS}>
              Search radius{" "}
              <span className="text-white/20 normal-case font-normal tracking-normal">
                (arcsec)
              </span>
            </label>
            <input
              type="number"
              min="0.5"
              max="300"
              step="any"
              placeholder="5.0"
              value={form.radius_arcsec}
              onChange={(e) => updateForm("radius_arcsec", e.target.value)}
              className={INPUT_CLS}
            />
          </div>
        </div>

        {/* Observatory selector */}
        <div>
          <label className={LABEL_CLS}>Observatory</label>
          <select
            value={form.observatory_key}
            onChange={(e) => updateForm("observatory_key", e.target.value)}
            className="bg-white/[0.05] border border-white/[0.1] rounded-lg px-3 py-2 text-sm text-white/80 focus:outline-none focus:border-cosmos-500/50 transition-colors min-w-[min(260px,100%)] max-w-full"
            style={{
              backgroundColor: "#1c1c2e",
              color: "rgba(255,255,255,0.75)",
              borderColor: "rgba(255,255,255,0.12)",
              colorScheme: "dark",
            }}
          >
            {Object.entries(presets).map(([key, obs]) => (
              <option key={key} value={key}>
                {obs.name} — {obs.location}
              </option>
            ))}
            <option value={CUSTOM_KEY}>Custom coordinates…</option>
          </select>
          {/* A narrow select cuts its text off, so small phones get the name in full */}
          {presets[form.observatory_key] && (
            <p aria-hidden="true" className="min-[412px]:hidden text-[11px] text-white/50 mt-2">
              {presets[form.observatory_key].name} — {presets[form.observatory_key].location}
            </p>
          )}
          {form.observatory_key === ILMT_KEY && (
            <p className="text-[11px] text-white/40 mt-2 leading-relaxed">{ILMT_NOTE}</p>
          )}
        </div>

        {/* Custom coords — shown only when "custom" selected */}
        {isCustom && (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div>
              <label className={LABEL_CLS}>Latitude (°N)</label>
              <input
                type="number"
                min="-90"
                max="90"
                step="any"
                placeholder="29.36"
                value={form.obs_lat}
                onChange={(e) => updateForm("obs_lat", e.target.value)}
                required
                className={INPUT_CLS}
              />
            </div>
            <div>
              <label className={LABEL_CLS}>Longitude (°E)</label>
              <input
                type="number"
                min="-180"
                max="180"
                step="any"
                placeholder="79.69"
                value={form.obs_lon}
                onChange={(e) => updateForm("obs_lon", e.target.value)}
                required
                className={INPUT_CLS}
              />
            </div>
            <div>
              <label className={LABEL_CLS}>Elevation (m)</label>
              <input
                type="number"
                min="-500"
                max="5000"
                step="any"
                placeholder="0"
                value={form.obs_elevation}
                onChange={(e) => updateForm("obs_elevation", e.target.value)}
                className={INPUT_CLS}
              />
            </div>
          </div>
        )}

        <button
          type="submit"
          disabled={loading}
          className="flex items-center gap-2 px-5 py-2.5 rounded-lg bg-cosmos-600 hover:bg-cosmos-500 text-white text-sm font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <Search className="w-4 h-4" />
          {loading ? "Computing…" : "Run Follow-Up Query"}
        </button>
      </form>

      {/* ------------------------------------------------------------------ */}
      {/* Error state                                                          */}
      {/* ------------------------------------------------------------------ */}
      {error && (
        <div className="bg-red-500/10 border border-red-500/20 rounded-xl p-4 text-sm text-red-300">
          <p className="font-medium">Query failed</p>
          <p className="text-red-400/60 mt-1">{error}</p>
          <p className="text-red-400/40 mt-2 text-xs">
            Make sure the backend is running and reachable.
          </p>
        </div>
      )}

      {/* ------------------------------------------------------------------ */}
      {/* Loading skeleton                                                     */}
      {/* ------------------------------------------------------------------ */}
      {loading && (
        <div className="space-y-4 animate-pulse">
          <div className="h-20 bg-white/[0.04] rounded-xl" />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {SKELETON_ITEMS.map((i) => (
              <div key={i} className="h-52 bg-white/[0.04] rounded-xl" />
            ))}
          </div>
        </div>
      )}

      {/* ------------------------------------------------------------------ */}
      {/* Results                                                              */}
      {/* ------------------------------------------------------------------ */}
      {result && !loading && (
        <>
          {result.iau_star && <IauStarCard star={result.iau_star} />}

          {/* 2×2 card grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Objects in our own database */}
            <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5">
              <h3 className="text-[11px] font-medium text-white/40 uppercase tracking-wider mb-4 flex items-center gap-2">
                <span>🔭</span>
                In Rubin Scout&apos;s database
                <span className="ml-auto text-white/20 normal-case font-normal">
                  {result.database_matches_truncated
                    ? `nearest ${result.database_matches.length}`
                    : `${result.database_matches.length} match${
                        result.database_matches.length !== 1 ? "es" : ""
                      }`}
                </span>
              </h3>
              <DatabaseCard
                matches={result.database_matches}
                truncated={result.database_matches_truncated}
                radiusArcsec={result.query.radius_arcsec}
              />
            </div>

            {/* SIMBAD */}
            <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5">
              <h3 className="text-[11px] font-medium text-white/40 uppercase tracking-wider mb-4 flex items-center gap-2">
                <span>📚</span>
                SIMBAD Cross-match
              </h3>
              <SimbadCard
                simbad={result.simbad}
                status={result.simbad_status}
                message={result.simbad_message}
                host={result.simbad_host}
                radiusArcsec={result.simbad_radius_arcsec}
              />
            </div>

            {/* GW events */}
            <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5">
              <h3 className="text-[11px] font-medium text-white/40 uppercase tracking-wider mb-4 flex items-center gap-2">
                <span>🌊</span>
                GW Events
                <span className="ml-auto text-white/20 normal-case font-normal">
                  previous 30 days
                </span>
              </h3>
              <GWCard
                coincidences={result.gw_coincidence}
                notCompared={result.gw_not_compared}
              />
            </div>

            {/* Observatory Visibility */}
            <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-5">
              <h3 className="text-[11px] font-medium text-white/40 uppercase tracking-wider mb-1 flex items-center gap-2">
                <Eye className="w-3.5 h-3.5" />
                Observatory Visibility
              </h3>
              <p className="text-[11px] text-white/28 mb-4">{result.visibility.observatory_name}</p>
              <VisibilityResultCard
                vis={result.visibility}
                isIlmtSite={resultParams.observatoryKey === ILMT_KEY}
              />
            </div>
          </div>

          {/* Reproducible curl command */}
          <div className="bg-white/[0.03] border border-white/[0.06] rounded-xl p-4">
            <div className="flex items-center justify-between mb-2">
              <p className="text-[11px] text-white/30 uppercase tracking-wider">
                Reproducible query
              </p>
              <button
                onClick={copyCmd}
                className="flex items-center gap-1.5 text-[11px] text-white/30 hover:text-white/55 transition-colors"
              >
                {copied ? (
                  <Check className="w-3 h-3 text-green-400" />
                ) : (
                  <Copy className="w-3 h-3" />
                )}
                {copied ? "Copied!" : "Copy"}
              </button>
            </div>
            <pre className="text-[11px] font-mono text-white/50 overflow-x-auto whitespace-pre-wrap break-all leading-relaxed select-all">
              {`curl "${curlUrl}"`}
            </pre>
            <p className="text-[11px] text-white/40 mt-2 leading-relaxed">
              Visibility depends on the date this is run, not on the MJD. The
              database and SIMBAD can also change between runs.
            </p>
          </div>
        </>
      )}

      <p className="text-[11px] text-white/40 leading-relaxed">
        Sources:{" "}
        <SourceLink href="https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt">
          IAU Catalog of Star Names
        </SourceLink>
        , IAU Division C Working Group on Star Names, version 2022-04-04,
        Creative Commons Attribution, converted to JSON.{" "}
        <SourceLink href="https://simbad.cds.unistra.fr">SIMBAD</SourceLink>,
        operated at CDS, Strasbourg, France:{" "}
        <SourceLink href="https://doi.org/10.1051/aas:2000332">
          Wenger et al. 2000, A&amp;AS 143, 9
        </SourceLink>
        .
      </p>
    </div>
  );
}
