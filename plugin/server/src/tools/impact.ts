import { z } from "zod";
import { unwrap } from "../client";
import { cutList } from "../cut";
import { localError } from "../errors";
import { defineTool } from "./define";

const MAX_PATHS = 2000;
const MAX_PATH_CHARS = 500;
const SHOWN_PATH_CHARS = 160;
const FEATURE_LIMIT = 25;
const FEATURE_ID_LIMIT = 50;
const MATCHED_PATH_LIMIT = 6;
const UNMAPPED_PATH_LIMIT = 50;
const COUNT_LIMIT = 50;
const SCENARIO_LIMIT = 200;
export const RUN_BATCH_SIZE = 50;

function isNotBlank(text: string): boolean {
  return text.trim().length > 0;
}

function shown(path: string): string {
  return path.length <= SHOWN_PATH_CHARS ? path : `${path.slice(0, SHOWN_PATH_CHARS)}...`;
}

function batchesOf<Item>(items: readonly Item[], size: number): Item[][] {
  const batches: Item[][] = [];
  for (let start = 0; start < items.length; start += size) {
    batches.push(items.slice(start, start + size));
  }
  return batches;
}

export const mapChanges = defineTool({
  name: "map_changes",
  title: "Map changed files to features",
  description:
    "Read (nothing is saved or started). Maps the files a change touched to the features of the target's latest valid bundle, through the code patterns the manifest lists per feature, and picks the accepted scenarios of those features, smoke scenarios first. Pass paths exactly as git prints them (repository-relative, forward slashes, at most 2000 of 500 characters; for a rename pass the old and the new path). The tool never runs git: you run it. Returns feature_ids, features with their matched_paths, unmapped_paths (changed files no feature claims), scenario_batches (the selected scenario ids in groups of at most 50, which is what one subset start_run takes), scenario_count_by_feature, total_scenarios, truncated (the limit cut scenarios off), fallback and note. fallback smoke_tier with an unscoped_reason means the bundle lists no code patterns, so the paths cannot be mapped: the scenario_batches are then the smoke scenarios of every feature, not a subset of the change. An empty feature_ids with fallback none means no feature claims any changed file. Lists are cut and say so.",
  access: "read",
  idempotent: true,
  input: {
    target_id: z.string().uuid().optional().describe("Defaults to the target selected with get_target"),
    paths: z
      .array(z.string().min(1).max(MAX_PATH_CHARS).refine(isNotBlank, "a path must not be blank"))
      .min(1)
      .max(MAX_PATHS)
      .describe("Changed repository paths as git prints them, forward slashes"),
    limit: z.number().int().min(1).max(200).optional().describe("Most scenario ids to return, default 40"),
  },
  async handler(context, args) {
    const targetId = args.target_id ?? context.session.state.targetId;
    if (targetId === undefined) {
      throw localError("target_required", "Pass target_id or call get_target first so the session has a target");
    }
    const impact = await unwrap(
      context.api.client.POST("/api/v1/targets/{target_id}/impact", {
        params: { path: { target_id: targetId } },
        body: { paths: args.paths.map((path) => path.trim()), limit: args.limit ?? 40 },
      }),
    );
    const features = cutList(impact.features, FEATURE_LIMIT);
    const featureIds = cutList(impact.feature_ids, FEATURE_ID_LIMIT);
    const unmapped = cutList(impact.unmapped_paths, UNMAPPED_PATH_LIMIT);
    const scenarioIds = cutList(impact.scenario_ids, SCENARIO_LIMIT);
    const counts = cutList(Object.entries(impact.scenario_count_by_feature), COUNT_LIMIT);
    return {
      target_id: impact.target_id,
      bundle_id: impact.bundle_id,
      feature_ids: featureIds.items,
      feature_ids_total: featureIds.total,
      features: features.items.map((feature) => {
        const matched = cutList(feature.matched_paths, MATCHED_PATH_LIMIT);
        return {
          feature_id: feature.feature_id,
          matched_paths: matched.items.map(shown),
          matched_paths_total: matched.total,
        };
      }),
      features_total: features.total,
      unmapped_paths: unmapped.items.map(shown),
      unmapped_paths_total: unmapped.total,
      scenario_batches: batchesOf(scenarioIds.items, RUN_BATCH_SIZE),
      scenario_ids_total: scenarioIds.total,
      scenario_count_by_feature: Object.fromEntries(counts.items),
      total_scenarios: impact.total_scenarios,
      truncated: impact.truncated,
      fallback: impact.fallback,
      unscoped_reason: impact.unscoped_reason,
      note: impact.note,
      lists_truncated: features.truncated || featureIds.truncated || unmapped.truncated || counts.truncated,
    };
  },
});
