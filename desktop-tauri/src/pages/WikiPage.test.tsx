import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { useAppStore } from "../store/useAppStore";
import { WikiPage } from "./WikiPage";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderWiki(content: string) {
  const path = "concepts/speed";
  useAppStore.setState({ activeKb: "demo-kb", selectedWikiPath: path });
  vi.spyOn(apiClient, "listDocuments").mockResolvedValue({
    documents: [],
    document_count: 0,
    summaries: [],
    concepts: ["speed", "mass"],
    entities: [],
    reports: [],
  });
  vi.spyOn(apiClient, "readPage").mockImplementation(async (_kb, target) => ({
    path: target,
    content: target === path ? content : "# Mass\n\nGo back to [[concepts/speed|Speed note]].",
    validity: "current",
  }));
  vi.spyOn(apiClient, "getPageLinks").mockResolvedValue({
    status: "ok",
    target: path,
    outlinks: [],
    backlinks: [],
  });

  const client = new QueryClient();
  return render(
    <QueryClientProvider client={client}>
      <WikiPage />
    </QueryClientProvider>,
  );
}

it("keeps the rendered note when switching between reading and split modes", async () => {
  const content = "# Speed\n\nEnergy is $E=mc^2$.";
  const { container } = renderWiki(content);
  const title = await screen.findByRole("heading", { name: "Speed" });
  await waitFor(() => expect(container.querySelector(".katex")).not.toBeNull());
  const formula = container.querySelector(".katex");

  fireEvent.click(screen.getByRole("button", { name: "分屏" }));
  expect(screen.getByRole("textbox", { name: "Markdown 编辑器" })).toHaveValue(content);
  expect(screen.getByRole("heading", { name: "Speed" })).toBe(title);
  expect(container.querySelector(".katex")).toBe(formula);

  fireEvent.click(screen.getByRole("button", { name: "阅读" }));
  expect(screen.queryByRole("textbox", { name: "Markdown 编辑器" })).toBeNull();
  expect(screen.getByRole("heading", { name: "Speed" })).toBe(title);
  expect(container.querySelector(".katex")).toBe(formula);
});

it("renders formulas as they enter view and cancels pending work when leaving reading mode", async () => {
  const observer = {
    observe: vi.fn(),
    unobserve: vi.fn(),
    disconnect: vi.fn(),
  };
  let notify: IntersectionObserverCallback | undefined;
  vi.stubGlobal("IntersectionObserver", function (callback: IntersectionObserverCallback) {
    notify = callback;
    return observer;
  });
  const reveal = (target: Element) => {
    act(() => {
      notify?.(
        [{ target, isIntersecting: true } as IntersectionObserverEntry],
        observer as unknown as IntersectionObserver,
      );
    });
  };
  const cancelFrame = vi.spyOn(window, "cancelAnimationFrame");
  const { container } = renderWiki("# Speed\n\n$x^2$\n\n$y^2$\n\n$z^2$");
  await screen.findByRole("heading", { name: "Speed" });
  const [visible, offscreen, pending] = container.querySelectorAll("[data-katex-expr]");
  expect(observer.observe).toHaveBeenCalledWith(visible);
  expect(observer.observe).toHaveBeenCalledWith(offscreen);
  expect(container.querySelectorAll(".katex")).toHaveLength(0);

  reveal(visible);
  await waitFor(() => expect(visible.querySelector(".katex")).not.toBeNull());
  expect(offscreen.querySelector(".katex")).toBeNull();

  reveal(offscreen);
  await waitFor(() => expect(offscreen.querySelector(".katex")).not.toBeNull());
  reveal(pending);
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  expect(cancelFrame).toHaveBeenCalled();
  expect(observer.disconnect).toHaveBeenCalled();
  expect(pending.querySelector(".katex")).toBeNull();
});

it("follows a link back to the initial note after switching notes in the directory", async () => {
  renderWiki("# Speed");
  await screen.findByRole("heading", { name: "Speed" });
  fireEvent.click(screen.getByRole("button", { name: "mass" }));
  fireEvent.click(await screen.findByRole("link", { name: "Speed note" }));
  expect(await screen.findByRole("heading", { name: "Speed" })).toBeInTheDocument();
});
