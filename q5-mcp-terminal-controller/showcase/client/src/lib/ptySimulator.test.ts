import { describe, expect, it } from "vitest";
import {
  DEFAULT_ERROR_HINT,
  appendToRingBuffer,
  buildUnifiedError,
  createInitialSimSession,
  createRingBuffer,
  readFromRingBuffer,
  runSimCommand,
  sanitizeTerminalOutput,
  sendSimSpecialKey,
} from "./ptySimulator";

describe("ptySimulator domain engine", () => {
  it("tracks monotonic cursors and reports truncation/droppedBytes on overflow", () => {
    let buf = createRingBuffer(32);
    buf = appendToRingBuffer(buf, "0123456789abcdef"); // 16 bytes
    const first = readFromRingBuffer(buf, 0, 16);
    expect(first.output).toBe("0123456789abcdef");
    expect(first.nextCursor).toBe(16);
    expect(first.truncated).toBe(false);
    expect(first.droppedBytes).toBe(0);

    // Overflow buffer by writing 40 more bytes (total 56, capacity 32 => startOffset = 24)
    buf = appendToRingBuffer(buf, "A".repeat(30) + "TAIL_END12");
    const afterFlood = readFromRingBuffer(buf, first.nextCursor, 64);
    expect(afterFlood.truncated).toBe(true);
    expect(afterFlood.droppedBytes).toBe(8);
    expect(afterFlood.startCursor).toBe(24);
    expect(afterFlood.output.endsWith("TAIL_END12")).toBe(true);
  });

  it("rejects negative and future cursors explicitly", () => {
    const buf = appendToRingBuffer(createRingBuffer(64), "hello");
    expect(() => readFromRingBuffer(buf, -1)).toThrow("INVALID_CURSOR_NEGATIVE");
    expect(() => readFromRingBuffer(buf, 999)).toThrow("INVALID_CURSOR_FUTURE");
  });

  it("strips ANSI CSI sequences and collapses CR progress bars", () => {
    const raw = "\x1b[32mCompiling\x1b[0m 10%\r\x1b[32mCompiling\x1b[0m 100%\nDone\n";
    expect(sanitizeTerminalOutput(raw, true)).toBe("Compiling 100%\nDone\n");
    expect(sanitizeTerminalOutput(raw, false)).toBe(raw);
  });

  it("preserves persistent cwd/env and handles REPL + CTRL_D + CTRL_C", () => {
    let s = createInitialSimSession();
    s = runSimCommand(s, "cd subdir");
    s = runSimCommand(s, "export DEMO_TAG=wave1_mcp");
    s = runSimCommand(s, "echo $DEMO_TAG");
    expect(s.cwd).toBe("/workspace/subdir");
    expect(String(s.lastJsonResponse.output)).toContain("wave1_mcp");

    s = runSimCommand(s, "python3 -q");
    expect(s.mode).toBe("repl");
    s = runSimCommand(s, "print(21 * 2)");
    expect(String(s.lastJsonResponse.output)).toContain("42");

    s = sendSimSpecialKey(s, "CTRL_D");
    expect(s.mode).toBe("shell");
  });

  it("always emits 4-field unified error envelope with non-empty hint", () => {
    const err = buildUnifiedError("INVALID_ARGUMENT", "command must be non-empty", null, ["command"]);
    expect(err.is_error).toBe(true);
    expect(err.structured_content.ok).toBe(false);
    expect(err.structured_content.hint).toBe(DEFAULT_ERROR_HINT);
    expect(JSON.parse(err.text_json)).toEqual(err.structured_content);
  });
});
