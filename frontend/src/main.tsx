import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.tsx";
// Vendored fonts (DESIGN.md bans hotlinking): only the weights styles.scss/tokens.scss use.
// Chakra Petch: 700 (display), 600 (h1/h2/overline). Inter: 600 (h3/label-md), 400 (body/caption).
// JetBrains Mono: 400 (mono/mono-sm).
import "@fontsource/chakra-petch/700.css";
import "@fontsource/chakra-petch/600.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/600.css";
import "@fontsource/jetbrains-mono/400.css";
import "./styles.scss";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
