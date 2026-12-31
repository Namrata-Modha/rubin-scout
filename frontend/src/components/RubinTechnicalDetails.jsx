import { getSourceInfo } from "./SourceBadge";
import { formatUtcTimestamp, getClassInfo } from "../lib/cosmos";
import { bandName, reliabilityText, scorePercent } from "../lib/rubinWording";

/** Label, value and an optional note. A row whose value is missing is left out. */
function Rows({ title, rows, children }) {
  const present = rows.filter(([, value]) => value != null && value !== "");
  if (present.length === 0 && !children) return null;
  return (
    <section>
      <h3 className="font-semibold text-white">{title}</h3>
      <dl className="mt-2 divide-y divide-white/10">
        {present.map(([label, value, note]) => (
          <div key={label} className="grid gap-x-6 py-2 text-sm sm:grid-cols-[14rem_1fr]">
            <dt className="text-white/70">{label}</dt>
            <dd className="min-w-0">
              <span className="break-words font-mono text-white/90">{value}</span>
              {note && <span className="block leading-relaxed text-white/70">{note}</span>}
            </dd>
          </div>
        ))}
      </dl>
      {children}
    </section>
  );
}

const fixed = (value, digits, unit = "") => (value == null ? null : `${value.toFixed(digits)}${unit}`);

/** Everything measured or reported for a Rubin alert, closed until asked for. */
export default function RubinTechnicalDetails({ data, externalId, history, comparison }) {
  const coords = data.coords ?? {};
  const b = data.brightness ?? {};
  const quality = data.quality;
  const info = getClassInfo(data.classification);
  const source = getSourceInfo(data.alert_type);
  const time = (iso) => (iso ? formatUtcTimestamp(iso) : null);

  return (
    <details className="border-t border-white/15 pt-5">
      <summary className="cursor-pointer font-semibold text-white">All the technical details</summary>
      <div className="mt-6 space-y-8">
        <Rows
          title="This alert"
          rows={[
            ["Survey", source.label, `${source.fullName}. ${source.description}`],
            ["Alert ID (diaSourceId)", externalId],
            ["Rubin object", data.object_id],
            ["Fink selection", `${info.emoji} ${info.name}`, `${info.short}. ${info.description}`],
            ["Detected", time(data.detected_at)],
            ["Ingested", time(data.ingested_at)],
          ]}
        />
        <Rows
          title="Position and time"
          rows={[
            ["Direction", data.constellation],
            ["Right ascension", fixed(coords.ra ?? data.ra, 4, "°")],
            ["Declination", fixed(coords.dec ?? data.dec, 4, "°"), "South is negative"],
            ["Observed (MJD)", fixed(coords.mjd, 4)],
            ["Observed (JD)", fixed(coords.jd, 3)],
            ["Filter band", b.band, "Which filter caught it"],
          ]}
        />
        <Rows
          title="Brightness"
          rows={[
            ["Magnitude (AB)", fixed(b.magnitude, 2), "Brightness: a lower number is brighter"],
            ["Change vs. reference", b.flux_njy < 0 ? "Fainter" : null, "No magnitude, see below"],
            [
              "Difference flux",
              fixed(b.flux_njy, 1, " nJy"),
              b.flux_err_njy != null ? `± ${b.flux_err_njy.toFixed(1)} nJy` : null,
            ],
            ["Signal-to-noise", fixed(b.snr, 1, "σ"), "How far above the noise"],
          ]}
        >
          {comparison && <p className="mt-2 text-sm leading-relaxed text-white/70">{comparison}</p>}
          {b.snr_explanation && (
            <p className="mt-1 text-sm leading-relaxed text-white/70">{b.snr_explanation}</p>
          )}
        </Rows>
        {quality && (
          <Rows
            title="Detection quality"
            rows={[
              ["Reliability", quality.reliability == null ? null : reliabilityText(quality.reliability), quality.hint],
              ["Reliability version", quality.reliability_version && `v${quality.reliability_version}`],
            ]}
          />
        )}
        {data.classifier_scores?.length > 0 && (
          <Rows
            title="Fink LSST classifiers"
            rows={data.classifier_scores.map((s) => [s.label, s.value == null ? null : scorePercent(s.value)])}
          >
            <p className="mt-2 text-sm leading-relaxed text-white/70">
              Only the classifiers Fink ran on this alert are shown. Rubin has no kilonova or
              superluminous-supernova model, so those scores are absent rather than empty.
            </p>
          </Rows>
        )}
        {data.crossmatch?.length > 0 && (
          <Rows title="Catalog cross-match" rows={data.crossmatch.map((m) => [m.label, m.value])} />
        )}
        {history?.points.length > 0 && (
          <section>
            <h3 className="font-semibold text-white">Sightings that can be compared fairly</h3>
            <div className="mt-2 max-h-80 overflow-y-auto" tabIndex={0} role="region" aria-label="Table of sightings">
              <table className="w-full text-left text-sm text-white/90">
                <thead className="text-white/70">
                  <tr>
                    <th className="py-1.5 pr-3 font-normal">Time (UTC)</th>
                    <th className="py-1.5 pr-3 font-normal">Filter</th>
                    <th className="py-1.5 font-normal">Difference flux (µJy)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/10">
                  {history.points.map((p) => (
                    <tr key={p.id}>
                      <td className="py-1.5 pr-3">{formatUtcTimestamp(p.time).replace(" UTC", "")}</td>
                      <td className="py-1.5 pr-3">{bandName(p.band)}</td>
                      <td className="py-1.5 font-mono">
                        {p.flux_ujy.toFixed(2)} ± {p.flux_err_ujy.toFixed(2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </details>
  );
}
