import type { FindingStatus, InvariantPack, LabelSubjectType, TrendMetric } from "./types";

const CATALOG_ROOT = ["catalog"] as const;

export const qk = {
  me: () => ["me"] as const,
  system: {
    all: () => ["system"] as const,
    health: () => ["system", "health"] as const,
    dependencies: () => ["system", "dependencies"] as const,
    schemas: () => ["system", "schemas"] as const,
    schema: (name: string, version: number) => ["system", "schemas", name, version] as const,
  },
  plans: {
    all: () => ["plans"] as const,
    lists: () => ["plans", "list"] as const,
    list: (filters: object) => ["plans", "list", filters] as const,
    detail: (planId: string) => ["plans", "detail", planId] as const,
    previews: () => ["plans", "preview"] as const,
    preview: (selection: object) => ["plans", "preview", selection] as const,
  },
  runs: {
    all: () => ["runs"] as const,
    lists: () => ["runs", "list"] as const,
    list: (filters: object) => ["runs", "list", filters] as const,
    forRun: (runId: string) => ["runs", runId] as const,
    detail: (runId: string) => ["runs", runId, "detail"] as const,
    events: (runId: string) => ["runs", runId, "events"] as const,
    eventsTail: (runId: string) => ["runs", runId, "events", "tail"] as const,
    scenarios: (runId: string, filters?: object) =>
      filters === undefined
        ? (["runs", runId, "scenarios"] as const)
        : (["runs", runId, "scenarios", filters] as const),
    scenarioFacets: (runId: string, scenarioTotal: number) =>
      ["runs", runId, "scenario-facets", scenarioTotal] as const,
    browserSessions: (runId: string) => ["runs", runId, "browser-sessions"] as const,
    stats: (runId: string) => ["runs", runId, "stats"] as const,
    invariants: (runId: string, filters?: object) =>
      filters === undefined
        ? (["runs", runId, "invariants"] as const)
        : (["runs", runId, "invariants", filters] as const),
    diff: (runId: string, against: string | null) => ["runs", runId, "diff", against] as const,
    report: (runId: string) => ["runs", runId, "report"] as const,
    reportHtml: (runId: string) => ["runs", runId, "report-html"] as const,
    gate: (runId: string) => ["runs", runId, "gate"] as const,
  },
  runScenarios: {
    all: () => ["run-scenarios"] as const,
    detail: (runScenarioId: string) => ["run-scenarios", "detail", runScenarioId] as const,
  },
  steps: {
    all: () => ["steps"] as const,
    detail: (stepId: string) => ["steps", "detail", stepId] as const,
  },
  scenarios: {
    all: () => ["scenarios"] as const,
    lists: () => ["scenarios", "list"] as const,
    list: (filters: object) => ["scenarios", "list", filters] as const,
    detail: (scenarioId: string) => ["scenarios", "detail", scenarioId] as const,
    versions: (scenarioId: string) => ["scenarios", "versions", scenarioId] as const,
    provenance: (scenarioId: string) => ["scenarios", "provenance", scenarioId] as const,
    validate: (hash: string) => ["scenarios", "validate", hash] as const,
  },
  coverage: {
    all: () => ["coverage"] as const,
    map: (targetId: string, planId: string | null, filters: object) =>
      ["coverage", targetId, planId, filters] as const,
  },
  mutants: {
    all: () => ["mutants"] as const,
    list: (targetId: string, filters?: object) =>
      filters === undefined
        ? (["mutants", targetId] as const)
        : (["mutants", targetId, filters] as const),
  },
  mutation: {
    all: () => ["mutation"] as const,
    summary: (targetId: string) => ["mutation", "summary", targetId] as const,
    runs: (targetId: string, mutantId: string | null) =>
      ["mutation", "runs", targetId, mutantId] as const,
    run: (mutationRunId: string) => ["mutation", "run", mutationRunId] as const,
  },
  calibration: {
    all: () => ["calibration"] as const,
    report: (targetId: string | null) => ["calibration", "report", targetId] as const,
  },
  dashboard: {
    all: () => ["dashboard"] as const,
    summary: (targetId: string | null) => ["dashboard", targetId] as const,
  },
  schedules: {
    all: () => ["schedules"] as const,
    lists: () => ["schedules", "list"] as const,
    list: (planId: string | null, filters?: object) =>
      filters === undefined
        ? (["schedules", "list", planId] as const)
        : (["schedules", "list", planId, filters] as const),
    detail: (scheduleId: string) => ["schedules", "detail", scheduleId] as const,
    schema: () => ["schedules", "schema"] as const,
  },
  notifications: {
    all: () => ["notifications"] as const,
    unread: () => ["notifications", "unread"] as const,
    list: (filters: object) => ["notifications", "list", filters] as const,
  },
  users: {
    all: () => ["users"] as const,
    lists: () => ["users", "list"] as const,
    list: (filters: object) => ["users", "list", filters] as const,
  },
  retention: () => ["retention"] as const,
  proposals: {
    all: () => ["proposals"] as const,
    current: (targetId: string) => ["proposals", "current", targetId] as const,
  },
  tokens: {
    all: () => ["tokens"] as const,
    mine: () => ["tokens", "mine"] as const,
    forUser: (userId: string) => ["tokens", "user", userId] as const,
  },
  agentSessions: {
    all: () => ["agent-sessions"] as const,
    forTarget: (targetId: string) => ["agent-sessions", { targetId }] as const,
  },
  auditEvents: {
    all: () => ["audit-events"] as const,
    list: (filters: object) => ["audit-events", filters] as const,
  },
  seeds: {
    all: () => ["seeds"] as const,
    lists: () => ["seeds", "list"] as const,
    list: (targetId: string) => ["seeds", "list", targetId] as const,
    detail: (seedId: string) => ["seeds", "detail", seedId] as const,
  },
  oracle: {
    all: () => ["oracle"] as const,
    templateLists: () => ["oracle", "templates"] as const,
    templates: (filters: object) => ["oracle", "templates", filters] as const,
    template: (templateId: string) => ["oracle", "template", templateId] as const,
    result: (resultId: string) => ["oracle", "result", resultId] as const,
    results: (templateId: string) => ["oracle", "results", templateId] as const,
  },
  probes: (filters?: object) =>
    filters === undefined ? (["probes"] as const) : (["probes", filters] as const),
  labels: {
    all: () => ["labels"] as const,
    queues: () => ["labels", "queue"] as const,
    queue: (filters: object) => ["labels", "queue", filters] as const,
    lists: () => ["labels", "list"] as const,
    list: (filters: object) => ["labels", "list", filters] as const,
    own: (subjectType: LabelSubjectType, subjectId: string) =>
      ["labels", "own", subjectType, subjectId] as const,
    stats: () => ["labels", "stats"] as const,
  },
  findings: {
    all: () => ["findings"] as const,
    lists: () => ["findings", "list"] as const,
    list: (filters: object, status?: FindingStatus) =>
      status === undefined
        ? (["findings", "list", filters] as const)
        : (["findings", "list", filters, status] as const),
    detail: (findingId: string) => ["findings", "detail", findingId] as const,
    occurrences: (findingId: string) => ["findings", "occurrences", findingId] as const,
    repro: (findingId: string) => ["findings", "repro", findingId] as const,
    explanations: (findingId: string) => ["findings", "explanations", findingId] as const,
  },
  invariants: {
    all: () => ["invariants"] as const,
    catalog: (pack?: InvariantPack) => ["invariants", "catalog", pack ?? null] as const,
  },
  trends: {
    all: () => ["trends"] as const,
    series: (targetId: string, metric: TrendMetric, range: string, planId: string | null) =>
      ["trends", targetId, metric, range, planId] as const,
  },
  settings: () => ["settings"] as const,
  targets: {
    all: () => ["targets"] as const,
    options: () => ["targets", "options"] as const,
    lists: () => ["targets", "list"] as const,
    list: (filters: object) => ["targets", "list", filters] as const,
    detail: (targetId: string) => ["targets", "detail", targetId] as const,
    prompts: (targetId: string, templateName?: string) =>
      templateName === undefined
        ? (["targets", "prompts", targetId] as const)
        : (["targets", "prompts", targetId, templateName] as const),
    environment: (targetId: string) => ["targets", "environment", targetId] as const,
    health: (targetId: string) => ["targets", "health", targetId] as const,
    bundles: (targetId: string) => ["targets", "bundles", targetId] as const,
    setup: (targetId: string) => ["targets", "setup", targetId] as const,
  },
  promptIssues: {
    detail: (promptIssueId: string) => ["prompt-issues", promptIssueId] as const,
    explain: (findingId: string) => ["prompt-issues", "explain", findingId] as const,
    author: (targetId: string, cellIds: readonly string[]) =>
      ["prompt-issues", "author", targetId, cellIds] as const,
    hooks: (bundleId: string) => ["prompt-issues", "hooks", bundleId] as const,
    mutants: (targetId: string, invariantIds: readonly string[]) =>
      ["prompt-issues", "mutants", targetId, invariantIds] as const,
  },
  promptTemplates: {
    all: () => ["prompt-templates"] as const,
    list: () => ["prompt-templates", "list"] as const,
    detail: (name: string, version?: number) =>
      version === undefined
        ? (["prompt-templates", "detail", name] as const)
        : (["prompt-templates", "detail", name, version] as const),
  },
  bundles: {
    all: () => ["bundles"] as const,
    detail: (bundleId: string) => ["bundles", "detail", bundleId] as const,
    diff: (bundleId: string, against: string | null) =>
      ["bundles", "diff", bundleId, against] as const,
    files: (bundleId: string) => ["bundles", "files", bundleId] as const,
    file: (bundleId: string, path: string) => ["bundles", "file", bundleId, path] as const,
  },
  catalogRoot: () => CATALOG_ROOT,
  catalog: (targetId: string, bundleId: string | null, filters: object) =>
    [...CATALOG_ROOT, targetId, bundleId, filters] as const,
  appKinds: () => ["app-kinds"] as const,
  limits: () => ["limits"] as const,
  demo: () => ["demo"] as const,
  trust: (runId: string | null, targetId: string | null) => ["trust", runId, targetId] as const,
  traceability: (targetId: string) => ["traceability", targetId] as const,
  questions: (targetId: string, filters?: object) =>
    filters === undefined
      ? (["questions", targetId] as const)
      : (["questions", targetId, filters] as const),
  liveSessions: {
    all: () => ["live-sessions"] as const,
    lists: () => ["live-sessions", "list"] as const,
    list: (targetId: string, filters: object) =>
      ["live-sessions", "list", targetId, filters] as const,
    detail: (sessionId: string) => ["live-sessions", "detail", sessionId] as const,
  },
} as const;
