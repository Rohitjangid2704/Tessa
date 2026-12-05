import { z } from "zod";
import { unwrap } from "../client";
import { cutList } from "../cut";
import { localError } from "../errors";
import { defineTool } from "./define";

const GLOB_LIST_LIMIT = 200;
const PATHSPEC_PREFIX = ":(glob)";

export const bundleWatch = defineTool({
  name: "bundle_watch",
  title: "Bundle watch",
  description:
    "Read. Says what is needed to decide cheaply whether the manifest of the latest valid bundle still follows the code: the bundle id and version, the commit it was written from (source_commit, null when it records none), and watch_globs, the repository path patterns whose change should trigger a refresh (route files, migrations and schema files by default, plus the code paths the manifest names). git_pathspecs is the same list written for git, each entry prefixed with :(glob). With no valid bundle, bundle_id is null and only the defaults are returned. The repository is not visible to Tessa: compare the commit with HEAD using git.",
  access: "read",
  input: {
    target_id: z.string().uuid().optional().describe("Defaults to the target selected with get_target"),
  },
  async handler(context, args) {
    const targetId = args.target_id ?? context.session.state.targetId;
    if (targetId === undefined) {
      throw localError("target_required", "Pass target_id or call get_target first so the session has a target");
    }
    const watch = await unwrap(
      context.api.client.GET("/api/v1/targets/{target_id}/bundle/watch", {
        params: { path: { target_id: targetId } },
      }),
    );
    const globs = cutList(watch.watch_globs, GLOB_LIST_LIMIT);
    return {
      target_id: watch.target_id,
      has_bundle: watch.bundle_id !== null,
      bundle_id: watch.bundle_id,
      bundle_version: watch.bundle_version,
      source_commit: watch.source_commit,
      source_branch: watch.source_branch,
      source_dirty: watch.source_dirty,
      watch_globs: globs.items,
      git_pathspecs: globs.items.map((glob) => `${PATHSPEC_PREFIX}${glob}`),
      manifest_globs: cutList(watch.manifest_globs, GLOB_LIST_LIMIT).items,
      watch_globs_total: globs.total,
      watch_globs_truncated: globs.truncated,
    };
  },
});
