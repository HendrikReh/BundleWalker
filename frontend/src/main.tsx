import { StrictMode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { cockpitPrefix } from "./api/client";
import { createQueryClient } from "./api/queryClient";
import { AppRoutes } from "./app/routes";
import "./styles/fonts.css";
import "./styles/base.css";
import "./styles/workspaces.css";
import "./styles/import.css";

const queryClient = createQueryClient();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename={cockpitPrefix || "/"}>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
