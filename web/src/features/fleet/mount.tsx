import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { I18nProvider } from "../../i18n";
import { ToastProvider } from "../../ui/Toast";
import { FleetPage } from "./FleetPage";
import "../../styles/global.css";
import "../../ui/theme";

// the page of several robots: no robot to connect to, so none of state/robot.tsx
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <ToastProvider>
        <FleetPage />
      </ToastProvider>
    </I18nProvider>
  </StrictMode>,
);
