/**
 * Every sentence the Rubin alert page writes about an alert, in one pure function.
 *
 * Rules it keeps:
 * - A missing value leaves its sentence out.
 * - "Extra light" is only said when the difference flux is positive.
 * - "Fading" and "brightening" are only said when every filter with a trend agrees
 *   and none has turned.
 * - It never says what the object is, only what a catalog or a model reported.
 */
import { getClassInfo } from "./cosmos";

const BAND_NAMES = {
  u: "u (ultraviolet)", g: "g (green)", r: "r (red)",
  i: "i (infrared)", z: "z (infrared)", y: "y (infrared)",
};
const BAND_COLOURS = {
  u: "ultraviolet", g: "green", r: "red", i: "infrared", z: "infrared", y: "infrared",
};

const RUBIN_ARCSEC_PER_PIXEL = 0.2;
const FAINTEST_STAR_BY_EYE = 6;
// After this many days without a newer night, "has been fading" is no longer now.
const STILL_CURRENT_DAYS = 30;
const DAY_MS = 86400000;
// Filters that turned within this many days of each other share one date.
const SAME_TURN_DAYS = 3;

const NUMBER_WORDS = [
  "zero", "one", "two", "three", "four", "five", "six",
  "seven", "eight", "nine", "ten", "eleven", "twelve",
];

export const bandName = (band) => BAND_NAMES[band] ?? `${band} filter`;

const CLUE =
  "How the light changes in each colour is one of the clues astronomers use to work out what something is.";

/** "a", "a and b", "a, b and c". */
function listOf(items) {
  return items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

const times = (n) => (n === 1 ? "once" : n === 2 ? "twice" : `${n.toLocaleString("en-US")} times`);

/** A UTC date, with the year only when it is not the current one. Null if unusable. */
function utcDate(iso, now, options = { month: "long", day: "numeric" }) {
  const date = new Date(iso ?? NaN);
  if (Number.isNaN(date.getTime())) return null;
  const year = date.getUTCFullYear() === now.getUTCFullYear() ? {} : { year: "numeric" };
  return date.toLocaleDateString("en-US", { timeZone: "UTC", ...options, ...year });
}

function duration(days) {
  const count = (n, unit) => `${NUMBER_WORDS[n] ?? n} ${unit}${n === 1 ? "" : "s"}`;
  if (days < 14) return count(days, "day");
  if (days < 84) return count(Math.round(days / 7), "week");
  return count(Math.round(days / 30.44), "month");
}

/**
 * The one direction every filter shares, or:
 * peaked:    at least one filter brightened and then faded, and the rest only brightened.
 * afterPeak: at least one filter peaked, and the rest only faded.
 * turned:    any other set with a filter that changed direction.
 * unclear:   no confirmed turn, but some filter has signs of one.
 * mixed:     no sign of a turn, but the filters do not agree.
 */
function agreedDirection(trends) {
  const directions = new Set(trends.map((t) => t.direction));
  if (["peaked", "dipped", "varied"].some((d) => directions.has(d))) {
    const onlyPeaksAnd = (other) => [...directions].every((d) => d === "peaked" || d === other);
    if (onlyPeaksAnd("brightening")) return "peaked";
    return onlyPeaksAnd("fading") ? "afterPeak" : "turned";
  }
  if (directions.has("unclear")) return "unclear";
  return directions.size === 1 ? trends[0].direction : "mixed";
}

const colourOf = (band) => BAND_COLOURS[band] ?? `the ${band} filter`;

/** The colours that peaked, when that was (null if they differ), and how many others there are. */
function peakWording(trends, points, now) {
  const peaked = trends.filter((t) => t.direction === "peaked");
  const others = trends.filter((t) => t.direction !== "peaked");
  // Three filters are infrared. If only some of them peaked, the colour alone is not enough.
  const colours = new Set(peaked.map(({ band }) => {
    const shared = BAND_COLOURS[band] && others.some((o) => colourOf(o.band) === colourOf(band));
    return shared ? `${colourOf(band)} (${band})` : colourOf(band);
  }));

  const starts = peaked.map((t) => Date.parse(`${t.turn_night}T12:00:00Z`));
  let date = null;
  if (Math.max(...starts) - Math.min(...starts) <= SAME_TURN_DAYS * DAY_MS) {
    // The UTC time of the sightings on those nights, like every date on the page.
    const seen = peaked.flatMap(({ band }, i) => points
      .filter((p) => p.band === band)
      .map((p) => Date.parse(p.time))
      .filter((time) => time >= starts[i] && time < starts[i] + DAY_MS));
    if (seen.length) date = utcDate((Math.min(...seen) + Math.max(...seen)) / 2, now);
  }
  return { colours: listOf([...colours]), date, others: others.length };
}

/**
 * What the filters agree on, or null when there is no trend at all. Its dates are
 * those of the sightings in UTC, like every date on the page. The nights in
 * `trends` are named after the evening in Chile, often the day before.
 */
function agreedTrend(history, now) {
  const trends = history?.trends;
  if (!trends?.length) return null;
  const bands = new Set(trends.map((t) => t.band));
  const used = history.points.filter((p) => bands.has(p.band));
  const [first, last] = [used[0].time, used.at(-1).time];
  const days = (new Date(last) - new Date(first)) / DAY_MS;
  const precision = days < 28 ? { month: "long", day: "numeric" } : { month: "long" };
  const direction = agreedDirection(trends);
  return {
    direction,
    peak: direction === "peaked" || direction === "afterPeak" ? peakWording(trends, history.points, now) : null,
    moving: direction === "fading" || direction === "brightening",
    current: now - new Date(last) <= STILL_CURRENT_DAYS * DAY_MS,
    since: utcDate(first, now, precision),
    until: utcDate(last, now, precision),
    length: duration(Math.max(1, Math.round(days))),
  };
}

/** "fading since November", or "faded between May and June" once that is over. */
function movement(trend, verbPrefix = "") {
  const past = trend.direction === "fading" ? "faded" : "brightened";
  if (trend.current) return `${verbPrefix}${trend.direction} since ${trend.since}`;
  return trend.since === trend.until
    ? `${past} in ${trend.since}`
    : `${past} between ${trend.since} and ${trend.until}`;
}

const capitalised = (text) => text[0].toUpperCase() + text.slice(1);

/** Trends' numbers as [colour, lowest, highest], one entry for each colour. */
function rangeByColour(trends, valueOf) {
  const byColour = new Map();
  for (const t of trends) {
    const colour = colourOf(t.band);
    byColour.set(colour, [...(byColour.get(colour) ?? []), valueOf(t)]);
  }
  return [...byColour].map(([colour, values]) => [colour, Math.min(...values), Math.max(...values)]);
}

/** "35% in red and 30% to 34% in infrared", or null if any filter has no percentage. */
function percentByColour(trends) {
  if (trends.some((t) => t.percent_change == null)) return null;
  const ranges = rangeByColour(trends, (t) => Math.round(Math.abs(t.percent_change)));
  return listOf(ranges.map(([colour, low, high]) =>
    `${low === high ? low : `${low}% to ${high}`}% in ${colour}`));
}

const TIMES_FROM = 2;
/** One decimal below 10, whole numbers from there, and never "9.0". */
const ratioText = (ratio) => String(Number(ratio.toFixed(ratio < 10 ? 1 : 0)));

/**
 * "9.4 times what it was in red and 13 to 32 times in infrared", or null unless the
 * light at least doubled in some filter and both nights are above zero in all of them.
 */
function growthByColour(trends) {
  if (!trends.every((t) => t.first_flux_ujy > 0 && t.last_flux_ujy > 0)) return null;
  const ratioOf = (t) => t.last_flux_ujy / t.first_flux_ujy;
  if (!trends.some((t) => ratioOf(t) >= TIMES_FROM)) return null;
  return listOf(rangeByColour(trends, ratioOf).map(([colour, low, high], i) => {
    const [from, to] = [ratioText(low), ratioText(high)];
    return `${from === to ? from : `${from} to ${to}`} times ${i === 0 ? "what it was " : ""}in ${colour}`;
  }));
}

function peakText({ direction, peak, current }) {
  const { colours, date, others } = peak;
  const after = current ? "has faded since" : "faded after that";
  const parts = direction === "peaked" ? ["It brightened at first."] : [];
  if (date) parts.push(`In ${colours}, the brightest night was around ${date} and it ${after}.`);
  else if (current) parts.push(`In ${colours}, it has faded since its brightest night.`);
  else parts.push(`In ${colours}, it faded after its brightest night.`);
  if (others && direction === "afterPeak") {
    const [who, shows] = others === 1 ? ["filter", "shows"] : ["filters", "show"];
    parts.push(`The other ${who} ${current ? shows : "showed"} only fading.`);
  } else if (others) {
    const [who, does] = others === 1 ? ["filter", "does"] : ["filters", "do"];
    parts.push(`The other ${who} ${current ? `${does} not show a clear fade yet` : "did not show a clear fade"}.`);
  }
  return parts.join(" ");
}

function trendText(trend, trends, positive) {
  if (!trend) {
    return "All the sightings that can be compared are from one night, so there is no trend to show yet.";
  }
  if (trend.direction === "steady") {
    return `No clear change over ${trend.length} in the filters that can be compared fairly.`;
  }
  if (trend.peak) return peakText(trend);
  if (trend.direction === "turned") {
    return `Its brightness ${trend.current ? "has gone" : "went"} up and down, so there is no single direction.`;
  }
  if (trend.direction === "unclear") {
    return `There ${trend.current ? "are" : "were"} signs of a change, but they ${trend.current ? "are" : "were"} not clear enough to be sure of the direction.`;
  }
  if (trend.direction === "mixed") {
    return "The filters don't all show the same change, so there is no clear direction.";
  }
  const growth = positive && trend.direction === "brightening" ? growthByColour(trends) : null;
  if (growth) return `In ${trend.length} its extra light has grown to about ${growth}. ${CLUE}`;
  const percent = positive ? percentByColour(trends) : null;
  const verb = trend.direction === "fading" ? "dropped" : "grown";
  const change = percent
    ? `In ${trend.length} its extra light has ${verb} by about ${percent}.`
    : `Over ${trend.length} it got ${trend.direction === "fading" ? "fainter" : "brighter"} in every filter that can be compared fairly.`;
  return `${change} ${CLUE}`;
}

function leftOutText({ points, total_sightings: total, not_comparable: apart, unusable = 0 }) {
  if (!apart && !unusable) return null;
  const parts = [`Showing ${points.length} of ${total} sightings.`];
  if (apart) {
    const who = unusable
      ? `${apart} ${apart === 1 ? "is" : "are"}`
      : apart === 1 ? "The other is" : "The others are";
    const one = apart === 1;
    parts.push(
      `${who} left out because ${one ? "it" : "they"} can't be compared fairly: Fink didn't record ` +
      `which older photo ${one ? "it" : "they"} used, or it was a different one.`,
    );
  }
  if (unusable) {
    parts.push(
      `${unusable} ${unusable === 1 ? "is" : "are"} left out because a time, filter or brightness is missing.`,
    );
  }
  return parts.join(" ");
}

function chartWording(history, trend, positive, now) {
  const { points, trends, total_sightings: total } = history;
  let title = "Brightness over time";
  if (trend?.moving) title = capitalised(movement(trend));
  else if (trend?.direction === "afterPeak") title = trend.current ? "Fading after a peak" : "Faded after a peak";
  else if (trend?.peak) title = trend.current ? "Brightened, then started to fade" : "Brightened, then faded";
  const leftOut = leftOutText(history);
  if (points.length < 2) {
    let message = "Only one sighting can be compared fairly so far, so there is nothing to plot yet.";
    if (total === 0) message = "Fink returned no sightings of this object.";
    else if (total === 1) message = "Rubin has seen this once so far, so there is nothing to plot yet.";
    else if (points.length === 0) message = "None of the sightings can be compared fairly, so there is nothing to plot.";
    return { title, message, leftOut: total > 1 ? leftOut : null };
  }

  const bands = [...new Set(points.map((p) => p.band))];
  const infrared = bands.filter((b) => BAND_COLOURS[b] === "infrared").sort();
  const below = points.some((p) => p.flux_ujy < 0);
  const caption = [
    below
      ? "Light compared with the older photo, in microjanskys. Higher is brighter, and below zero is fainter than in the older photo."
      : "Extra light compared with the older photo, in microjanskys. Higher is brighter.",
    infrared.length === 1 && `The ${infrared[0]} filter is infrared.`,
    infrared.length > 1 && `The ${listOf(infrared)} filters are infrared.`,
  ].filter(Boolean).join(" ");

  const day = { month: "short", day: "numeric" };
  const from = utcDate(points[0].time, now, day);
  const to = utcDate(points.at(-1).time, now, day);
  const perBand = bands.map((band) => {
    const own = points.filter((p) => p.band === band);
    const [a, b] = [own[0], own.at(-1)].map((p) => p.flux_ujy.toFixed(1));
    return own.length === 1
      ? `${bandName(band)}: one sighting at ${a}.`
      : `${bandName(band)}: ${own.length} sightings, ${a} at first and ${b} at last.`;
  });
  return {
    title,
    text: trendText(trend, trends, positive),
    caption,
    leftOut,
    summary: `Chart of brightness in microjanskys, ${from === to ? from : `${from} to ${to}`}. ${perBand.join(" ")}`,
  };
}

const SCORE_LABELS = {
  snn_sn_vs_others: "Supernova, rather than something else",
  early_snia: "Type Ia supernova, caught early",
  // The class it guessed arrives as a number with no published name, so it is not named.
  cats: "CATS model's confidence in its own top guess",
};
const SCORE_ORDER = Object.keys(SCORE_LABELS);

/** A score from 0 to 1 as a percentage that never rounds to a certainty it is not. */
export function scorePercent(value) {
  const text = `${(value * 100).toFixed(1)}%`;
  if (value < 1 && text === "100.0%") return "over 99.9%";
  if (value > 0 && text === "0.0%") return "under 0.1%";
  return text;
}

/** Rubin's reliability, 0 to 1 with three decimals, under the same rule. */
export function reliabilityText(value) {
  const text = value.toFixed(3);
  if (value < 1 && text === "1.000") return "over 0.999";
  if (value > 0 && text === "0.000") return "under 0.001";
  return text;
}

function oneSignificantFigure(value) {
  return Number(value.toPrecision(1)).toLocaleString("en-US");
}

function scaleWording(brightness) {
  const facts = [];
  const { magnitude, snr, snr_explanation: explanation } = brightness;
  if (magnitude != null) {
    const ratio = 10 ** (0.4 * (magnitude - FAINTEST_STAR_BY_EYE));
    if (ratio >= 10) {
      facts.push({
        headline: `About ${oneSignificantFigure(ratio)} times fainter`,
        text: `than the faintest star you can see with your own eyes. That describes its extra light, which is magnitude ${magnitude.toFixed(2)}.`,
      });
    }
  }
  if (snr > 0) {
    facts.push({
      headline: `About ${snr < 10 ? Number(snr.toFixed(1)) : Math.round(snr)} times the noise`,
      text: explanation ?? null,
    });
  }
  return facts;
}

/**
 * @param alert   the detail response
 * @param history the history response, or null while it loads or after it failed
 */
export function rubinWording(alert, history = null, now = new Date()) {
  const brightness = alert.brightness ?? {};
  const flux = brightness.flux_njy;
  const positive = flux > 0;
  const negative = flux < 0;
  const place = alert.constellation;
  const something = place ? `Something in ${place}` : "Something";

  const catalog = Object.fromEntries((alert.crossmatch ?? []).map((m) => [m.key, m.value]));
  const { tns_name: name, tns_type: type } = catalog;

  const trend = agreedTrend(history, now);
  const total = history?.total_sightings;
  const firstSeen = utcDate(history?.first_seen, now);

  const lead = [];
  if (trend?.moving && negative) {
    const link = trend.direction === "fading" ? "and" : "but";
    lead.push(`${something} is fainter than in Rubin's older photo, ${link} ${movement(trend, "has been ")}.`);
  } else if (trend?.moving) {
    lead.push(`${something} ${movement(trend, "has been ")}.`);
  } else if (trend?.direction === "afterPeak") {
    const fades = `${trend.current ? "is fading" : "faded"} in every filter that can be compared fairly.`;
    lead.push(negative
      ? `${something} is fainter than in Rubin's older photo, and ${fades}`
      : `${something} ${fades}`);
  } else if (trend?.peak) {
    const { colours } = trend.peak;
    const peaked = trend.current
      ? `brightened, and has started to fade in ${colours}.`
      : `brightened, and then faded in ${colours}.`;
    if (negative) lead.push(`${something} is fainter than in Rubin's older photo.`, `It ${peaked}`);
    else lead.push(`${something} ${peaked}`);
  } else if (positive || negative) {
    lead.push(`${something} is ${positive ? "brighter" : "fainter"} than in Rubin's older photo.`);
  }
  if (total && firstSeen) {
    lead.push(`Rubin has seen it ${times(total)}${total === 1 ? ", on" : " since"} ${firstSeen}.`);
  }

  let nameNote = null;
  if (type) {
    nameNote = `The official discovery list (TNS) gave its type as ${type} when the alert was sent.`;
  } else if (name?.startsWith("AT ")) {
    nameNote = "“AT” is a temporary name. It means nobody had confirmed what this is when the alert was sent.";
  } else if (!name) {
    nameNote = "That title is our name for the Fink selection that picked this alert, not a confirmed type.";
  }

  const taken = utcDate(alert.detected_at, now);
  const patch = place ? `This patch of ${place}` : "This patch of sky";
  const changed = positive
    ? { title: "Leaves the extra light", caption: "This is what set off the alert", alt: "What is left after subtracting: the extra light that set off the alert." }
    : negative
      ? { title: "What changed", caption: "It is fainter here than in the older photo. This is what set off the alert", alt: "What changed between the two photos: this spot is fainter than before, which set off the alert." }
      : { title: "What changed", caption: "This is what set off the alert", alt: "What changed between the two photos, which set off the alert." };

  return {
    kicker: name ? "Rubin alert, already on the official discovery list" : "Rubin alert, selected by Fink",
    title: name ?? getClassInfo(alert.classification).name,
    lead,
    nameNote,
    finkUrl: alert.object_id ? `https://lsst.fink-portal.org/${alert.object_id}` : null,
    tnsUrl: name
      ? `https://www.wis-tns.org/object/${encodeURIComponent(name.replace(/^(AT|SN)\s+/, ""))}`
      : null,
    sky: {
      caption: `${patch} in an older sky survey, less than half as wide as the full Moon. The alert is inside the circle.`,
      alt: `Stars ${place ? `in ${place}` : "around the alert"} from an older sky survey, with the alert's position circled in the centre.`,
    },
    spotted: {
      intro: "Rubin takes a new photo, subtracts an older one of the same spot, and looks at what is left. These are its real images.",
      science: { title: "New photo", caption: taken ? `Taken ${taken}` : null, alt: "Rubin's new photo of the spot." },
      template: { title: "Minus the older photo", caption: "An earlier Rubin image of the same spot", alt: "Rubin's older photo of the same spot." },
      difference: changed,
      /** pixels: the image's real width. circled: whether the star field is on the page. */
      note: (pixels, circled) => [
        "The squares are Rubin's own pixels.",
        pixels > 0 && `Each image covers about ${Math.round(pixels * RUBIN_ARCSEC_PER_PIXEL)} arcseconds, a tiny speck${circled ? " at the centre of the circle above" : " of sky"}.`,
        "Each one is brightened separately, so compare shapes, not brightness.",
      ].filter(Boolean).join(" "),
    },
    chart: history ? chartWording(history, trend, positive, now) : null,
    chartFailed: "The brightness history couldn't be loaded right now.",
    scores: (alert.classifier_scores ?? [])
      .map((s) => ({ ...s, plainLabel: SCORE_LABELS[s.key] ?? s.label }))
      .sort((a, b) => SCORE_ORDER.indexOf(a.key) - SCORE_ORDER.indexOf(b.key)),
    scoresEnding: type
      ? `These are model scores, not proof. TNS already listed a type, ${type}, when the alert was sent.`
      : "These are model scores, not proof. Only a spectrum can confirm what it is.",
    scale: scaleWording(brightness),
    // The page's "fading" is about the history. One negative flux says less than that.
    comparison: negative
      ? "Fainter than the reference image. Rubin measures the difference between the two, which can be negative, and a negative difference has no magnitude."
      : positive ? brightness.explanation ?? null : null,
  };
}
