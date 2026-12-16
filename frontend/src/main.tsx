import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QuickReportPage, type QuickReportPageProps } from "./features/quick-report/QuickReportPage";
import "./styles.css";

const root = document.getElementById("quick-root");
const props = document.getElementById("quick-props");
if (root && props) {
  const data = JSON.parse(props.textContent ?? "{}") as Omit<QuickReportPageProps, "csrf">;
  const csrf = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content ?? "";
  createRoot(root).render(
    <StrictMode>
      <QuickReportPage {...data} csrf={csrf} />
    </StrictMode>,
  );
}
