/**
 * Which objects have a classifier score. Only ALeRCE rows do: TNS and CHIME/FRB
 * rows store a placeholder in classification_probability, never to be shown.
 */

export const FRB_CATALOG_STATUS = "listed in CHIME/FRB Catalog 1";

/** The stored spelling varies by writer ("alerce", "ALeRCE"). */
export function sourceKey(obj) {
  return (obj.broker_source || "").toLowerCase();
}

export function hasRealScore(obj) {
  // An API older than this page does not send has_real_score
  return (
    obj.has_real_score ??
    (sourceKey(obj) === "alerce" && obj.classification_probability != null)
  );
}

/** Whether TNS gives a type. Only meaningful for TNS objects. */
export function isTnsClassified(obj) {
  // An API older than this page does not send tns_classified
  return obj.tns_classified ?? Boolean(obj.classification);
}
