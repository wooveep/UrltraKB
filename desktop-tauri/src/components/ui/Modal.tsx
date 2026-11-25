import React, { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import { X } from "lucide-react";

const ModalPortalContext = createContext<HTMLElement | null>(null);

/**
 * Returns the host `<dialog>` element when rendered inside a native `<Modal>`,
 * allowing Radix Portals (such as `<Select>`) to render inside the dialog's top layer
 * rather than being hidden/inert behind `showModal()`.
 */
export function useModalPortalContainer(): HTMLElement | null {
  return useContext(ModalPortalContext);
}

export interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title?: string;
  description?: string;
  ariaLabel?: string;
  size?: "sm" | "md" | "lg" | "command";
  hideHeader?: boolean;
  children: React.ReactNode;
}

const SIZE_CLASSES: Record<NonNullable<ModalProps["size"]>, string> = {
  sm: "max-w-md",
  md: "max-w-lg",
  lg: "max-w-2xl",
  command: "max-w-xl",
};

/**
 * Native `<dialog>` modal following modern web dialog guidance:
 * - Opens with `showModal()` for built-in top-layer, inert background, Esc dismiss, and focus return.
 * - Uses `closedby="any"` with bounding-rect pointerdown/pointerup fallback when `closedBy` is unsupported.
 * - Omits redundant `role="dialog"` / `aria-modal`.
 */
export const Modal: React.FC<ModalProps> = ({
  open,
  onOpenChange,
  title,
  description,
  ariaLabel,
  size = "md",
  hideHeader = false,
  children,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [portalContainer, setPortalContainer] = useState<HTMLElement | null>(null);
  const titleId = useId();
  const descId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    setPortalContainer(dialog);
    if (!dialog) return;

    if (open) {
      if (!dialog.open) {
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else {
          // JSDOM fallback for Vitest environments lacking HTMLDialogElement.showModal
          dialog.setAttribute("open", "");
        }
      }
    } else if (dialog.open) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    }
  }, [open]);

  // Native close event + pointerdown/pointerup light-dismiss fallback when `closedBy` is unsupported
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleClose = () => {
      dialog.returnValue = "";
      onOpenChange(false);
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && typeof dialog.showModal !== "function") {
        e.preventDefault();
        onOpenChange(false);
      }
    };

    dialog.addEventListener("close", handleClose);
    dialog.addEventListener("keydown", handleKeyDown);

    const supportsClosedBy =
      typeof HTMLDialogElement !== "undefined" && "closedBy" in HTMLDialogElement.prototype;

    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const rect = dialog.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) return false;
      return (
        e.clientX < rect.left ||
        e.clientX > rect.right ||
        e.clientY < rect.top ||
        e.clientY > rect.bottom
      );
    };

    const onPointerDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };

    const onPointerUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) {
        pressedOutside = false;
        if (typeof dialog.close === "function") dialog.close();
        else onOpenChange(false);
      }
    };

    if (!supportsClosedBy) {
      dialog.addEventListener("pointerdown", onPointerDown);
      dialog.addEventListener("pointerup", onPointerUp);
    }

    return () => {
      dialog.removeEventListener("close", handleClose);
      dialog.removeEventListener("keydown", handleKeyDown);
      if (!supportsClosedBy) {
        dialog.removeEventListener("pointerdown", onPointerDown);
        dialog.removeEventListener("pointerup", onPointerUp);
      }
    };
  }, [open, onOpenChange]);

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: "any" } as Record<string, string>)}
      aria-labelledby={title && !hideHeader ? titleId : undefined}
      aria-describedby={description && !hideHeader ? descId : undefined}
      aria-label={!title || hideHeader ? ariaLabel || title : undefined}
      className={`m-auto w-[calc(100vw-2rem)] ${SIZE_CLASSES[size]} overflow-visible rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-frosted)] text-[var(--text-primary)] shadow-[var(--shadow-modal)] backdrop-blur-xl`}
    >
      <ModalPortalContext.Provider value={portalContainer}>
        <div className="overflow-hidden rounded-2xl">
          {!hideHeader && title && (
            <div className="flex items-start justify-between gap-3 border-b border-[var(--border-divider)] px-5 py-4">
              <div className="min-w-0">
                <h1
                  id={titleId}
                  className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
                >
                  {title}
                </h1>
                {description && (
                  <p
                    id={descId}
                    className="mt-1 text-[0.8125rem] leading-normal text-[var(--text-secondary)]"
                  >
                    {description}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => onOpenChange(false)}
                aria-label="关闭对话框"
                className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          )}
          <div className={hideHeader ? "" : "p-5"}>{children}</div>
        </div>
      </ModalPortalContext.Provider>
    </dialog>
  );
};
