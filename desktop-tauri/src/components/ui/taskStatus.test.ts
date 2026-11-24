import { describe, expect, it } from "vitest";
import {
  getTaskStatusLabel,
  getTaskStatusTone,
  getUnitStatusLabel,
  getUnitStatusTone,
  isUnitFailed,
  isUnitRetryable,
  isUnitSucceeded,
} from "./taskStatus";

describe("taskStatus shared mappings", () => {
  it("maps task statuses to semantic badge tones and Chinese labels", () => {
    expect(getTaskStatusTone("running")).toBe("accent");
    expect(getTaskStatusTone("failed")).toBe("error");
    expect(getTaskStatusTone("partial")).toBe("deferred");
    expect(getTaskStatusTone("completed")).toBe("repaired");
    expect(getTaskStatusTone("queued")).toBe("neutral");

    expect(getTaskStatusLabel("running")).toBe("执行中");
    expect(getTaskStatusLabel("partial")).toBe("部分完成");
    expect(getTaskStatusLabel("custom_state")).toBe("custom_state");
  });

  it("maps unit statuses and retry/completion predicates consistently", () => {
    expect(getUnitStatusTone("FAILED")).toBe("error");
    expect(getUnitStatusTone("PARTIAL_PUBLISHED")).toBe("deferred");
    expect(getUnitStatusTone("SUCCEEDED_WITH_WARNINGS")).toBe("warning");
    expect(getUnitStatusTone("SUCCEEDED")).toBe("repaired");
    expect(getUnitStatusLabel("PARTIAL_PUBLISHED")).toBe("部分发布");

    expect(isUnitSucceeded("SUCCEEDED")).toBe(true);
    expect(isUnitSucceeded("SUCCEEDED_WITH_WARNINGS")).toBe(true);
    expect(isUnitSucceeded("FAILED")).toBe(false);

    expect(isUnitFailed("FAILED")).toBe(true);
    expect(isUnitFailed("BLOCKED")).toBe(true);
    expect(isUnitFailed("SUCCEEDED")).toBe(false);

    expect(isUnitRetryable("FAILED", 0)).toBe(true);
    expect(isUnitRetryable("PARTIAL_PUBLISHED", 0)).toBe(true);
    expect(isUnitRetryable("SUCCEEDED", 2)).toBe(true);
    expect(isUnitRetryable("SUCCEEDED", 0)).toBe(false);
  });
});
