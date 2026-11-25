import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Modal } from "./Modal";

describe("Modal (native <dialog>)", () => {
  it("renders native <dialog> without redundant role/aria-modal and closes cleanly", async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();

    const { container } = render(
      <Modal
        open={true}
        onOpenChange={onOpenChange}
        title="新建知识库"
        description="初始化本地目录"
      >
        <p>模态框内容</p>
      </Modal>,
    );

    const dialog = container.querySelector("dialog");
    expect(dialog).toBeInTheDocument();
    expect(dialog).not.toHaveAttribute("role");
    expect(dialog).not.toHaveAttribute("aria-modal");
    expect(dialog).toHaveAttribute("aria-labelledby");
    expect(screen.getByRole("heading", { level: 1, name: "新建知识库" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "关闭对话框" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("attaches native close listener when transitioning from closed to open", () => {
    const onOpenChange = vi.fn();
    const { container, rerender } = render(
      <Modal open={false} onOpenChange={onOpenChange} title="新建知识库">
        <p>内容</p>
      </Modal>,
    );
    expect(container.querySelector("dialog")).not.toBeInTheDocument();

    rerender(
      <Modal open={true} onOpenChange={onOpenChange} title="新建知识库">
        <p>内容</p>
      </Modal>,
    );

    const dialog = container.querySelector("dialog");
    expect(dialog).toBeInTheDocument();
    dialog?.dispatchEvent(new Event("close"));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});
