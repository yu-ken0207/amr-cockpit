import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { I18nProvider } from "./i18n";
import { RobotProvider } from "./state/robot";
import { ToastProvider } from "./ui/Toast";
import "./styles/global.css";
import "./ui/theme";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <RobotProvider>
        <ToastProvider>
          <App />
        </ToastProvider>
      </RobotProvider>
    </I18nProvider>
  </StrictMode>,
);
