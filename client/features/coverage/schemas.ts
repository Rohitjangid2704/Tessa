import {
  createSearchParamsCodec,
  enumListParam,
  stringListParam,
  textParam,
} from "@/lib/search-params";
import { CELL_STATUSES } from "./labels";

export const COVERAGE_REFETCH_THROTTLE_MS = 1000;
export const VIRTUALIZE_ROW_THRESHOLD = 200;
export const AUTHOR_PROMPT_WARN_BYTES = 100 * 1024;
export const COVERAGE_SCENARIOS_PAGE_SIZE = 50;

export const coverageFiltersCodec = createSearchParamsCodec({
  plan_id: textParam(64),
  area: stringListParam(),
  status: enumListParam(CELL_STATUSES),
});

export type CoverageFilterValues = ReturnType<typeof coverageFiltersCodec.parse>;
