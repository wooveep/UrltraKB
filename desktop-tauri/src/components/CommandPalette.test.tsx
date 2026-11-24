import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CommandPalette } from "./CommandPalette";
import { useAppStore } from "../store/useAppStore";
import type { KbSummaryItem } from "../api/types";

const sampleKbs: KbSummaryItem[] = [
  {
    name: "ai-papers",
    path: "/data/kb/ai-papers",
    document_count: 14,
    has_raw: true,
  },
  {
    name: "product-specs",
    path: "/data/kb/product-specs",
    document_count: 6,
    has_raw: true,
  },
];

describe("CommandPalette", () => {
  beforeEach(() => {
    useAppStore.setState({
      activeNav: "overview",
      activeKb: "ai-papers",
      themeMode: "system",
      commandPaletteOpen: false,
    });
  });

  it("opens via Ctrl+K / Cmd+K shortcut", () => {
    const onOpenChange = vi.fn();
    render(<CommandPalette open={false} onOpenChange={onOpenChange} kbs={sampleKbs} />);

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(onOpenChange).toHaveBeenCalledWith(true);

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(onOpenChange).toHaveBeenCalledTimes(2);
  });

  it("filters and switches knowledge base, page navigation, theme and validation mode", async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const onSwitchValidationMode = vi.fn();

    render(
      <CommandPalette
        open={true}
        onOpenChange={onOpenChange}
        kbs={sampleKbs}
        onSwitchValidationMode={onSwitchValidationMode}
      />,
    );

    const searchInput = screen.getByLabelText("搜索命令、页面或知识库");

    // Switch KB via search + Enter
    await user.type(searchInput, "product-specs");
    expect(screen.getByText("product-specs")).toBeInTheDocument();
    await user.keyboard("{Enter}");
    expect(useAppStore.getState().activeKb).toBe("product-specs");
    expect(onOpenChange).toHaveBeenCalledWith(false);

    // Filter to strict validation mode and click
    await user.clear(searchInput);
    await user.type(searchInput, "strict");
    await user.click(screen.getByRole("option", { name: /严格审计/ }));
    expect(onSwitchValidationMode).toHaveBeenCalledWith("strict");

    // Filter to dark theme and click
    await user.clear(searchInput);
    await user.type(searchInput, "深色主题");
    await user.click(screen.getByRole("option", { name: /切换为深色主题/ }));
    expect(useAppStore.getState().themeMode).toBe("dark");
  });
});
