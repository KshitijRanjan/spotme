import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Photo } from "@/lib/api";
import ResultsGrid from "@/components/ResultsGrid";
import Lightbox from "@/components/Lightbox";

const mk = (n: number): Photo[] =>
  Array.from({ length: n }, (_, i) => ({ id: `p${i + 1}`, url: `/o${i + 1}.jpg`, thumb_url: `/t${i + 1}.jpg` }));

beforeEach(() => {
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
  document.body.style.overflow = "";
});

async function open(n: number, total: number) {
  const user = userEvent.setup();
  render(
    <main data-testid="bg">
      <ResultsGrid photos={mk(total)} onRetake={() => {}} />
    </main>,
  );
  const opener = screen.getByRole("button", { name: new RegExp(`open photo ${n} of ${total}$`, "i") });
  await user.click(opener);
  return { user, opener, dlg: screen.getByRole("dialog") };
}

describe("Lightbox keyboard and focus", () => {
  it("Tab from the last focusable wraps to the first; Shift+Tab from the first wraps to the last", async () => {
    const { user, dlg } = await open(2, 5);
    const nodes = Array.from(dlg.querySelectorAll<HTMLElement>("button:not(:disabled), a[href]"));
    nodes[nodes.length - 1].focus();
    await user.tab();
    expect(document.activeElement).toBe(nodes[0]);
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(nodes[nodes.length - 1]);
    expect(dlg).toContainElement(document.activeElement as HTMLElement);
  });

  it("reaching the last photo by Next moves focus into the dialog; Esc closes and returns focus to opener", async () => {
    const { user, opener, dlg } = await open(1, 3);
    const next = () => within(dlg).getByRole("button", { name: /next/i });
    await user.click(next());
    await user.click(next());
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o3.jpg");
    expect(next()).toBeDisabled();
    expect(dlg).toContainElement(document.activeElement as HTMLElement);
    expect(document.activeElement).not.toBe(document.body);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("after reaching the end ArrowLeft navigates and Tab stays inside", async () => {
    const { user, dlg } = await open(2, 3);
    await user.click(within(dlg).getByRole("button", { name: /next/i }));
    await user.keyboard("{ArrowLeft}");
    expect(within(dlg).getByRole("img")).toHaveAttribute("src", "/o2.jpg");
    await user.tab();
    await user.tab();
    await user.tab();
    expect(dlg).toContainElement(document.activeElement as HTMLElement);
  });

  it("Esc works even if focus was lost to body", async () => {
    const { user } = await open(1, 3);
    (document.activeElement as HTMLElement).blur();
    expect(document.activeElement).toBe(document.body);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("removes its keydown listener on unmount", () => {
    const onClose = vi.fn();
    const { unmount } = render(<Lightbox photos={mk(2)} index={0} onIndex={() => {}} onClose={onClose} />);
    unmount();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });

  it("locks body scroll and restores it on close; background is inert", async () => {
    document.body.style.overflow = "scroll";
    const { user } = await open(1, 3);
    expect(document.body.style.overflow).toBe("hidden");
    expect(screen.getByTestId("bg").closest("[inert]")).not.toBeNull();
    await user.keyboard("{Escape}");
    expect(document.body.style.overflow).toBe("scroll");
    expect(screen.getByTestId("bg").closest("[inert]")).toBeNull();
  });

  it("clicking the backdrop closes", async () => {
    const { user, dlg } = await open(1, 3);
    await user.click(dlg.parentElement as HTMLElement);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("clicking inside the dialog does not close", async () => {
    const { user, dlg } = await open(1, 3);
    await user.click(within(dlg).getByRole("img"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows a neutral placeholder when original and thumbnail both fail", async () => {
    const { dlg } = await open(1, 2);
    fireEvent.error(within(dlg).getByRole("img"));
    fireEvent.error(within(dlg).getByRole("img"));
    expect(within(dlg).getByTestId("lightbox-placeholder")).toBeInTheDocument();
    expect(dlg.querySelector("img")).toBeNull();
  });

  it("focus goes to the grid when the opener is gone after closing on another page", async () => {
    const { user, dlg } = await open(24, 30);
    await user.click(within(dlg).getByRole("button", { name: /next/i }));
    await user.keyboard("{Escape}");
    expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toHaveAttribute("tabindex", "-1");
  });
});
