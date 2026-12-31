import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, ExternalLink } from "lucide-react";
import RubinBrightnessChart from "../components/RubinBrightnessChart";
import RubinTechnicalDetails from "../components/RubinTechnicalDetails";
import { getSourceInfo } from "../components/SourceBadge";
import { getRubinHistory, rubinImageUrl, rubinSkyUrl } from "../lib/api";
import { formatTimeSince } from "../lib/cosmos";
import { rubinWording, scorePercent } from "../lib/rubinWording";

const ORANGE = "#ffab5c";
const PERIWINKLE = "#91a7ff";
const LINK =
  "inline-flex items-center gap-1 text-cosmos-300 underline underline-offset-4 hover:text-white";
const KINDS = ["science", "template", "difference"];

function Heading({ children }) {
  return <h2 className="text-2xl font-semibold tracking-tight text-white">{children}</h2>;
}

// ── Hero ──────────────────────────────────────────────────────────────────────

function SkyImage({ externalId, wording, onFail }) {
  return (
    <figure>
      <div className="relative aspect-[4/3] overflow-hidden rounded-xl bg-black/40">
        <img
          src={rubinSkyUrl(externalId)}
          alt={wording.alt}
          onError={onFail}
          className="h-full w-full object-cover"
        />
        <svg
          viewBox="0 0 400 300"
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 h-full w-full"
          fill="none"
          stroke={ORANGE}
          strokeWidth="1.5"
        >
          <circle cx="200" cy="150" r="15" />
          <path d="M200 118v12M200 170v12M168 150h12M220 150h12" />
        </svg>
      </div>
      <figcaption className="mt-2 text-sm leading-relaxed text-white/70">{wording.caption}</figcaption>
    </figure>
  );
}

function Hero({ data, externalId, words, skyFailed, onSkyFail }) {
  return (
    <section
      className={skyFailed ? "" : "grid items-center gap-8 md:grid-cols-[4fr_5fr]"}
      data-testid="hero"
    >
      <div className="min-w-0">
        <p className="text-sm" style={{ color: ORANGE }}>{words.kicker}</p>
        <h1 className="mt-3 break-words text-4xl font-semibold tracking-tight text-white sm:text-5xl">
          {words.title}
        </h1>
        {/* Tall enough for the longer sentence that the history brings. */}
        <p className="mt-4 min-h-[7rem] text-lg leading-7 text-white/90 md:min-h-[5.25rem]">
          {words.lead.join(" ")}
        </p>
        {words.nameNote && <p className="mt-4 leading-relaxed text-white/75">{words.nameNote}</p>}
        <p className="mt-4 flex flex-wrap gap-x-6 gap-y-2">
          {words.finkUrl && (
            <a href={words.finkUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
              See it on Fink <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          )}
          {words.tnsUrl && (
            <a href={words.tnsUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
              See it on TNS <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          )}
        </p>
        {(data.detected_at || data.ingested_at) && (
          <p className="mt-4 flex flex-wrap gap-x-4 text-sm text-white/70">
            {data.detected_at && <span>Detected {formatTimeSince(data.detected_at)}</span>}
            {data.ingested_at && <span>Ingested {formatTimeSince(data.ingested_at)}</span>}
          </p>
        )}
      </div>
      {!skyFailed && <SkyImage externalId={externalId} wording={words.sky} onFail={onSkyFail} />}
    </section>
  );
}

// ── Rubin's three images ──────────────────────────────────────────────────────

function RubinImage({ externalId, kind, wording, failed, onFail, onLoad }) {
  const isResult = kind === "difference";
  return (
    <figure>
      <div
        className="flex aspect-square items-center justify-center overflow-hidden rounded-lg bg-white/[0.06]"
        style={isResult ? { outline: `2px solid ${ORANGE}` } : undefined}
      >
        {failed ? (
          <p className="text-sm text-white/70">Not available</p>
        ) : (
          <img
            src={rubinImageUrl(externalId, kind)}
            alt={wording.alt}
            onError={onFail}
            onLoad={(event) => onLoad(event.currentTarget.naturalWidth)}
            className="h-full w-full"
            style={{ imageRendering: "pixelated" }}
          />
        )}
      </div>
      <figcaption className="mt-3">
        <span className="block font-semibold text-white" style={isResult ? { color: ORANGE } : undefined}>
          {wording.title}
        </span>
        {wording.caption && <span className="block text-sm text-white/70">{wording.caption}</span>}
      </figcaption>
    </figure>
  );
}

function HowRubinSpottedIt({ externalId, words, circled }) {
  const [failed, setFailed] = useState({});
  const [pixels, setPixels] = useState(null);
  if (KINDS.every((kind) => failed[kind])) return null;
  return (
    <section>
      <Heading>How Rubin spotted it</Heading>
      <p className="mt-2 max-w-xl leading-relaxed text-white/75">{words.intro}</p>
      <div className="mt-5 grid gap-6 sm:grid-cols-3 sm:gap-5">
        {KINDS.map((kind) => (
          <RubinImage
            key={kind}
            externalId={externalId}
            kind={kind}
            wording={words[kind]}
            failed={failed[kind]}
            onFail={() => setFailed((f) => ({ ...f, [kind]: true }))}
            onLoad={(width) => setPixels((known) => known ?? (width || null))}
          />
        ))}
      </div>
      <p className="mt-5 min-h-[7.5rem] max-w-xl text-sm leading-relaxed text-white/70 sm:min-h-[4.5rem]">
        {words.note(pixels, circled)}
      </p>
    </section>
  );
}

// ── Brightness history ────────────────────────────────────────────────────────

function History({ status, history, words, failedText }) {
  if (status !== "ready") {
    return (
      <section aria-busy={status === "loading"}>
        <Heading>Brightness over time</Heading>
        {status === "failed" ? (
          <p className="mt-2 text-white/75">{failedText}</p>
        ) : (
          <>
            <p className="mt-2 min-h-[3.25rem] text-white/75">Loading the brightness history…</p>
            <div className="mt-5 h-[24rem] rounded-xl bg-white/[0.05]" />
          </>
        )}
      </section>
    );
  }
  return (
    <section>
      <Heading>{words.title}</Heading>
      <p className="mt-2 min-h-[3.25rem] max-w-2xl leading-relaxed text-white/75">
        {words.message ?? words.text}
      </p>
      {words.message ? (
        words.leftOut && <p className="mt-2 text-sm leading-relaxed text-white/70">{words.leftOut}</p>
      ) : (
        <div className="mt-5 min-h-[24rem] rounded-xl bg-[#111d38] p-4">
          <RubinBrightnessChart points={history.points} summary={words.summary} />
          <p className="mt-3 text-sm leading-relaxed text-white/75">{words.caption}</p>
          {words.leftOut && (
            <p className="mt-2 text-sm leading-relaxed text-white/75">{words.leftOut}</p>
          )}
        </div>
      )}
    </section>
  );
}

// ── Scores and scale ──────────────────────────────────────────────────────────

function Scores({ scores, ending }) {
  return (
    <section>
      <Heading>What the software thinks</Heading>
      <div className="mt-4 space-y-5">
        {scores.map((score) => {
          const value = Math.min(Math.max(score.value, 0), 1);
          return (
            <div key={score.key}>
              <p className="flex items-baseline justify-between gap-4 text-white/90">
                <span>{score.plainLabel}</span>
                <span className="whitespace-nowrap font-semibold">{scorePercent(value)}</span>
              </p>
              <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-white/[0.12]" aria-hidden="true">
                <div
                  className="h-full rounded-full"
                  style={{ width: `${value * 100}%`, background: score.key === "cats" ? PERIWINKLE : ORANGE }}
                />
              </div>
              {score.hint && <p className="mt-1.5 text-sm leading-relaxed text-white/70">{score.hint}</p>}
            </div>
          );
        })}
      </div>
      <p className="mt-5 leading-relaxed text-white/80">{ending}</p>
    </section>
  );
}

function Scale({ facts }) {
  return (
    <section>
      <Heading>To put it in scale</Heading>
      <div className="mt-4 space-y-5">
        {facts.map((fact) => (
          <div key={fact.headline}>
            <p className="text-2xl font-semibold tracking-tight text-white sm:text-3xl">{fact.headline}</p>
            {fact.text && <p className="mt-1 leading-relaxed text-white/75">{fact.text}</p>}
          </div>
        ))}
      </div>
    </section>
  );
}

// ── Page ──────────────────────────────────────────────────────────────────────

/**
 * The page for one Rubin alert. LiveAlertDetail keys it on the alert's ID, so all
 * state here belongs to one alert only.
 */
export default function RubinAlertDetail({ externalId, data }) {
  const [skyFailed, setSkyFailed] = useState(false);
  const [history, setHistory] = useState(null);
  const [historyStatus, setHistoryStatus] = useState("loading");

  useEffect(() => {
    let current = true;
    getRubinHistory(externalId)
      .then((answer) => {
        if (!current) return;
        setHistory(answer);
        setHistoryStatus("ready");
      })
      .catch(() => current && setHistoryStatus("failed"));
    return () => {
      current = false;
    };
  }, [externalId]);

  const words = useMemo(() => rubinWording(data, history), [data, history]);

  return (
    <div className="mx-auto max-w-4xl space-y-14 pb-6">
      <div>
        <Link to="/live-sky" className="inline-flex items-center gap-1.5 text-sm text-cosmos-300 hover:text-white">
          <ArrowLeft className="h-4 w-4" aria-hidden="true" /> Back to Live Sky
        </Link>
        <div className="mt-4">
          <Hero
            data={data}
            externalId={externalId}
            words={words}
            skyFailed={skyFailed}
            onSkyFail={() => setSkyFailed(true)}
          />
        </div>
      </div>

      <HowRubinSpottedIt externalId={externalId} words={words.spotted} circled={!skyFailed} />

      <History
        status={historyStatus}
        history={history}
        words={words.chart}
        failedText={words.chartFailed}
      />

      {(words.scores.length > 0 || words.scale.length > 0) && (
        <div className="grid gap-12 md:grid-cols-2 md:gap-10">
          {words.scores.length > 0 && <Scores scores={words.scores} ending={words.scoresEnding} />}
          {words.scale.length > 0 && <Scale facts={words.scale} />}
        </div>
      )}

      <RubinTechnicalDetails
        data={data}
        externalId={externalId}
        history={history}
        comparison={words.comparison}
      />

      <footer className="max-w-2xl border-t border-white/15 pt-5 text-sm leading-relaxed text-white/70">
        Alert data and Rubin images from the Fink broker (Möller et al. 2021, MNRAS 501, 3272),
        processing the {getSourceInfo(data.alert_type).fullName} alert stream. Classifications by
        Fink&apos;s CATS and SuperNNova models. Star field from the Digitized Sky Survey, STScI/NASA,
        coloured by CDS.
      </footer>
    </div>
  );
}
