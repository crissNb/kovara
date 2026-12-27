import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "../styles/theme.css";
import "./graph-app.css";
import { GraphApp } from "./GraphApp";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <GraphApp />
  </StrictMode>
);
