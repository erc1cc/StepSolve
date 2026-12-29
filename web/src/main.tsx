import "mathlive/fonts.css";
import "mathlive/static.css";
import "./app.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { phoneCode } from "./capture";
import { PhonePage } from "./PhonePage";
import { isStatusPage } from "./status";
import { StatusPage } from "./StatusPage";
import { startTracking } from "./track";

// A phone that scanned a desktop's QR code gets the camera page instead.
const code = phoneCode(window.location.hash);
const status = isStatusPage(window.location.pathname);
if (!code && !status) startTracking();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {code ? <PhonePage code={code} /> : status ? <StatusPage /> : <App />}
  </StrictMode>,
);
