import { useTranslation } from "react-i18next";

import {
  type Facet,
  REFERENCE_FACETS,
  searchQuery,
  useSearchFacets,
  useSeenFacetLabel,
} from "../api/hooks/search.ts";
import { ERROR, HELP, SMALL_BUTTON } from "../widgets/styles.ts";
import { FacetGroup, type ShownFacet, type ShownValue } from "./FacetGroup.tsx";
import { isFacetSelected, tickedValues, toggleFacet } from "./searchParams.ts";

/** The facets of the rail, in the order the API answers them. */
const RAIL = ["class", ...REFERENCE_FACETS, "has_iiif", "status"] as const;

interface FacetRailProps {
  /** The page's URL query. */
  params: URLSearchParams;
  /** The facets that came with the results: `status`, counted on their page. */
  pageFacets: readonly Facet[];
  onChange: (params: URLSearchParams) => void;
}

/**
 * The facets of a search with their counts (`GET /api/search/facets`). Each facet's counts leave
 * out its own filter, so the other values of a ticked group keep theirs.
 *
 * The results never wait for this: while counts load, the ones before stay and the region is
 * `aria-busy`. A ticked value is always listed, so that it can be unticked: without a count when
 * its facet is late, failed, or no longer has it among its values.
 */
export function FacetRail({ params, pageFacets, onChange }: FacetRailProps) {
  const { t } = useTranslation(["search", "common"]);
  const counted = useSearchFacets(searchQuery(params));
  const seenLabel = useSeenFacetLabel();
  const facets = [...(counted.data?.facets ?? []), ...pageFacets];

  const shown = RAIL.map((name): ShownFacet => {
    const facet = facets.find((candidate) => candidate.name === name);
    const values: ShownValue[] = facet?.values ?? [];
    const unlisted = tickedValues(params, name)
      .filter((value) => !values.some((listed) => listed.value === value))
      .map((value) => ({ value, label: seenLabel(name, value), count: null }));
    return { name, page_only: name === "status", values: [...values, ...unlisted] };
  }).filter((facet) => facet.values.length > 0);

  const retry = (
    <button
      type="button"
      className={`${SMALL_BUTTON} self-start`}
      onClick={() => void counted.refetch()}
    >
      {t("common:action.retry")}
    </button>
  );
  return (
    <div className="flex flex-col gap-5" aria-busy={counted.isFetching} data-testid="facets">
      {counted.isError && (
        <div role="alert" className="flex flex-col gap-2">
          <p className={ERROR}>{t("search:facets_unavailable")}</p>
          {retry}
        </div>
      )}
      {counted.data !== undefined && counted.data.missing.length > 0 && (
        <div role="status" className="flex flex-col gap-2">
          <p className={HELP}>{t("search:facets_missing")}</p>
          {retry}
        </div>
      )}
      {counted.isPending && (
        <div className="flex flex-col gap-3">
          <p className={HELP}>{t("search:facets_loading")}</p>
          <div aria-hidden="true" className="flex flex-col gap-3">
            {[0, 1, 2, 3, 4, 5].map((line) => (
              <span key={line} className="h-4 rounded-sm bg-sunken" />
            ))}
          </div>
        </div>
      )}
      {shown.map((facet) => (
        <FacetGroup
          key={facet.name}
          facet={facet}
          isSelected={(value) => isFacetSelected(params, facet.name, value)}
          onToggle={(value, on) => onChange(toggleFacet(params, facet.name, value, on))}
        />
      ))}
    </div>
  );
}
