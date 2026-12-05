import {
  adapterStep,
  adapterTier0Failed,
  graphqlStep,
  websocketStep,
  wirePayload,
} from "../factories/adapter-steps";
import type { StepRequest, StepResponse, WebsocketMessage } from "@/lib/api/types";
import { registerStepFixtureGroup, type StepFixture } from "./steps";

export const ADAPTER_GROUPS = {
  websocket: "adapter-websocket",
  graphql: "adapter-graphql",
  forward: "adapter-forward",
} as const;

const API_BASE = "https://gracie-api.qa.example.test";
const WS_BASE = "wss://gracie-api.qa.example.test";
const MANY_MESSAGES = 60;

function socketMessage(atMs: number, data: unknown): WebsocketMessage {
  return { at_ms: atMs, data: JSON.stringify(data) };
}

const WEBSOCKET_STEPS: StepFixture[] = [
  {
    name: "websocketSession",
    content: websocketStep(
      {
        kind: "websocket",
        url: `${WS_BASE}/ws/property-events`,
        messages_sent: [
          socketMessage(0, { type: "subscribe", channel: "property_events" }),
          socketMessage(900, { type: "ping" }),
        ],
      },
      {
        kind: "websocket",
        messages_received: [
          socketMessage(120, { type: "subscribed", channel: "property_events" }),
          socketMessage(450, { type: "event", name: "issue.opened", room: "20003" }),
          socketMessage(910, { type: "pong" }),
        ],
        close_code: 1000,
        close_reason: "client closed the connection",
        truncated: false,
      },
      { label: "Subscribe to property events", latencyMs: 1040 },
    ),
  },
  {
    name: "websocketTruncated",
    content: websocketStep(
      {
        kind: "websocket",
        url: `${WS_BASE}/ws/property-events`,
        messages_sent: [socketMessage(0, { type: "subscribe", channel: "all" })],
      },
      {
        kind: "websocket",
        messages_received: Array.from({ length: MANY_MESSAGES }, (_, index) =>
          socketMessage(100 + index * 40, { type: "event", sequence: index + 1 }),
        ),
        close_code: 1006,
        close_reason: null,
        truncated: true,
      },
      {
        label: "Subscribe to every channel",
        latencyMs: 2600,
        responseTruncated: true,
        tier0: adapterTier0Failed([
          {
            check: "latency",
            message: "The connection did not close within 2000 ms",
            expected: 2000,
            actual: 2600,
          },
        ]),
      },
    ),
  },
  {
    name: "websocketNoClose",
    content: websocketStep(
      {
        kind: "websocket",
        url: `${WS_BASE}/ws/property-events`,
        messages_sent: [socketMessage(0, { type: "subscribe", channel: "guest_requests" })],
      },
      {
        kind: "websocket",
        messages_received: [],
        close_code: null,
        close_reason: null,
        truncated: false,
      },
      {
        label: "Subscribe to guest requests",
        latencyMs: 5000,
        ok: false,
        tier0: adapterTier0Failed([
          {
            check: "fields",
            message: "No message arrived within 5000 ms",
            expected: { min_messages: 1 },
            actual: { messages: 0 },
          },
        ]),
      },
    ),
  },
];

const OCCUPANCY_QUERY = `query OccupancySummary($week: String!) {
  occupancy(week: $week) {
    date
    occupied
    total
  }
}`;

const GRAPHQL_STEPS: StepFixture[] = [
  {
    name: "graphqlOk",
    content: graphqlStep(
      {
        kind: "graphql",
        url: `${API_BASE}/graphql`,
        operation_name: "OccupancySummary",
        query: OCCUPANCY_QUERY,
        variables: { week: "2026-W40" },
      },
      {
        kind: "graphql",
        status: 200,
        data: {
          occupancy: [
            { date: "2026-09-28", occupied: 112, total: 140 },
            { date: "2026-09-29", occupied: 118, total: 140 },
            { date: "2026-09-30", occupied: 121, total: 140 },
          ],
        },
        errors: [],
      },
      { label: "Read the weekly occupancy", latencyMs: 210 },
    ),
  },
  {
    name: "graphqlErrors",
    content: graphqlStep(
      {
        kind: "graphql",
        url: `${API_BASE}/graphql`,
        operation_name: "OccupancySummary",
        query: OCCUPANCY_QUERY,
        variables: { week: "2026-W41" },
      },
      {
        kind: "graphql",
        status: 200,
        data: { occupancy: null },
        errors: [
          {
            message: "Not authorised to read occupancy for property 77",
            path: ["occupancy"],
            extensions: { code: "FORBIDDEN", property_id: 77 },
          },
          {
            message: "Cannot resolve field rooms.guest on a closed room",
            path: ["occupancy", "0", "rooms", "3", "guest"],
            extensions: null,
          },
        ],
      },
      {
        label: "Read the occupancy of another property",
        latencyMs: 180,
        tier0: adapterTier0Failed([
          {
            check: "fields",
            message: "The response carried 2 GraphQL errors",
            expected: { errors: 0 },
            actual: { errors: 2 },
          },
        ]),
      },
    ),
  },
  {
    name: "graphqlAnonymous",
    content: graphqlStep(
      {
        kind: "graphql",
        url: `${API_BASE}/graphql`,
        operation_name: null,
        query: "{ occupancy(week: $week) { date } }",
        variables: null,
      },
      {
        kind: "graphql",
        status: 400,
        data: null,
        errors: [
          {
            message: 'Variable "$week" is not defined',
            path: null,
            extensions: { code: "GRAPHQL_VALIDATION_FAILED" },
          },
        ],
      },
      {
        label: "Send an anonymous operation with a missing variable",
        latencyMs: 75,
        tier0: adapterTier0Failed([
          { check: "status", message: "Expected status 200, got 400", expected: 200, actual: 400 },
        ]),
      },
    ),
  },
];

const FORWARD_STEPS: StepFixture[] = [
  {
    name: "forwardExtraKeys",
    content: adapterStep(
      "graphql",
      wirePayload<StepRequest>({
        kind: "graphql",
        url: `${API_BASE}/graphql`,
        operation_name: "OccupancySummary",
        query: "query OccupancySummary { occupancy { total } }",
        variables: {},
        trace_id: "tr_8c1f2e44",
        retry: { max: 3, backoff_ms: 250 },
      }),
      wirePayload<StepResponse>({
        kind: "graphql",
        status: 200,
        data: { occupancy: { total: 18 } },
        errors: [],
        region: "eu-west-1",
        server_time: "2026-10-05T09:12:31.204Z",
      }),
      { label: "Run a GraphQL step whose payload carries extra fields", latencyMs: 340 },
    ),
  },
];

registerStepFixtureGroup({
  key: ADAPTER_GROUPS.websocket,
  cell: { feature_id: "access.read.who_am_i", role: "manager", interface_id: "rest_api" },
  attempts: [{ outcome: "fail", steps: WEBSOCKET_STEPS }],
});

registerStepFixtureGroup({
  key: ADAPTER_GROUPS.graphql,
  cell: {
    feature_id: "reports.read.occupancy_summary",
    role: "manager",
    interface_id: "rest_api",
  },
  attempts: [{ outcome: "fail", steps: GRAPHQL_STEPS }],
});

registerStepFixtureGroup({
  key: ADAPTER_GROUPS.forward,
  cell: { feature_id: "access.admin.manage_roles", role: "admin", interface_id: "rest_api" },
  attempts: [{ outcome: "pass", steps: FORWARD_STEPS }],
});
