import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Modal } from "./Modal";
import { Select, type SelectOption } from "./Select";

const MODE_OPTIONS: SelectOption[] = [
  {
    value: "lenient",
    label: "智能容错 (lenient · 推荐)",
    description: "自动修复格式偏差，单页失败转入待补队列",
    group: "校验策略",
  },
  {
    value: "strict",
    label: "严格审计 (strict)",
    description: "全量 Schema 与双链白名单强校验",
    group: "校验策略",
  },
];

describe("Select (Unified Radix Select)", () => {
  it("renders selected label, opens frosted popover, and invokes onValueChange on click", async () => {
    const user = userEvent.setup();
    const onValueChange = vi.fn();

    render(
      <Select
        ariaLabel="本次导入校验模式"
        value="lenient"
        onValueChange={onValueChange}
        options={MODE_OPTIONS}
      />,
    );

    const trigger = screen.getByRole("combobox", { name: "本次导入校验模式" });
    expect(trigger).toHaveTextContent("智能容错 (lenient · 推荐)");
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("校验策略")).toBeInTheDocument();
    expect(screen.getByText("全量 Schema 与双链白名单强校验")).toBeInTheDocument();

    const strictOption = screen.getByRole("option", { name: /严格审计/ });
    await user.click(strictOption);

    expect(onValueChange).toHaveBeenCalledWith("strict");
  });

  it("supports keyboard open and selection via ArrowDown + Enter", async () => {
    const user = userEvent.setup();
    const onValueChange = vi.fn();

    render(
      <Select
        ariaLabel="选择原文档"
        value=""
        placeholder="选择已入库文档..."
        onValueChange={onValueChange}
        options={[
          { value: "doc-1", label: "FlashAttention-3.pdf", meta: "24页" },
          { value: "doc-2", label: "PageIndex-Tree.pdf", meta: "18页" },
        ]}
      />,
    );

    const trigger = screen.getByRole("combobox", { name: "选择原文档" });
    expect(trigger).toHaveTextContent("选择已入库文档...");

    trigger.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("listbox")).toBeInTheDocument();

    await user.keyboard("{ArrowDown}{Enter}");
    expect(onValueChange).toHaveBeenCalledWith("doc-2");
  });

  it("portals options cleanly inside native Modal dialog top layer", async () => {
    const user = userEvent.setup();
    const onValueChange = vi.fn();

    const { container } = render(
      <Modal open={true} onOpenChange={() => {}} title="导入弹窗">
        <Select
          ariaLabel="弹窗内校验策略"
          value="lenient"
          onValueChange={onValueChange}
          options={MODE_OPTIONS}
        />
      </Modal>,
    );

    const trigger = screen.getByRole("combobox", { name: "弹窗内校验策略" });
    await user.click(trigger);

    const dialog = container.querySelector("dialog");
    const listbox = screen.getByRole("listbox");
    expect(dialog?.contains(listbox)).toBe(true);

    await user.click(screen.getByRole("option", { name: /严格审计/ }));
    expect(onValueChange).toHaveBeenCalledWith("strict");
  });
});
