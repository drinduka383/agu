import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "@/App";
import type { AguBootstrap } from "@/types";
import "@/index.css";

function readBootstrap(): AguBootstrap {
  const node = document.getElementById("agu-bootstrap");
  if (!node || !node.textContent) {
    throw new Error("Missing agu-bootstrap payload");
  }
  return JSON.parse(node.textContent) as AguBootstrap;
}

const rootEl = document.getElementById("root");
if (rootEl) {
  const boot = readBootstrap();
  createRoot(rootEl).render(
    <StrictMode>
      <App boot={boot} />
    </StrictMode>
  );
}
