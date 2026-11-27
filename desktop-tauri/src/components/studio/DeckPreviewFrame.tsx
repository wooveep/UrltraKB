import { useRef, type Ref } from "react";

export function DeckPreviewFrame({ title, html, baseUrl, frameRef }: {
  title: string;
  html: string;
  baseUrl?: string;
  frameRef: Ref<HTMLIFrameElement>;
}) {
  const sent = useRef(false);
  return (
    <iframe
      ref={frameRef}
      title={title}
      src={baseUrl ? `${baseUrl}/api/v1/deck-preview-frame` : undefined}
      srcDoc={baseUrl ? undefined : html}
      onLoad={(event) => {
        if (!baseUrl || sent.current) return;
        sent.current = true;
        // The sandbox has an opaque origin. Send only on the initial local
        // load, before the deck can navigate the frame to another document.
        event.currentTarget.contentWindow?.postMessage({ type: "ultrakb-deck", html }, "*");
      }}
      sandbox="allow-scripts"
      allowFullScreen
      className="h-full w-full border-0 bg-white"
    />
  );
}
