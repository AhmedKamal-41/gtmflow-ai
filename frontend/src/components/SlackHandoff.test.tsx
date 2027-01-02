import { describe, expect, it } from "vitest";
import { handoffResult } from "./SlackHandoff";

describe("Slack results", () => {
  it.each([
    ["success", false, "Delivered to Slack"],
    ["success", true, "Already delivered"],
    ["mock_success", false, "simulated"],
    ["mock_success", true, "Already simulated"],
    ["failed", false, "delivery failed"],
    ["unknown", false, "uncertain"],
    ["pending", false, "uncertain"],
  ] as const)("reports %s with replay %s", (status, replay, expected) => {
    const result = handoffResult({
      id: "attempt", lead_id: "lead", integration_type: "slack",
      status, replay, payload: {}, response_text: null, created_at: "2027-01-01",
    });
    expect(result).toContain(expected);
  });
});
