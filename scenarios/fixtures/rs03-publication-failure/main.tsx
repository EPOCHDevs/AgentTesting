import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { serialization } from "@epoch/stratifyx"
import { Tooltip } from "radix-ui"
import { createRoot } from "react-dom/client"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import RightPanelSlot from "../../src/components/layouts/LoggedInLayout/RightPanelSlot"
import { AuthContext } from "../../src/contextProviders/AuthProvider/AuthContext"
import RightPanelProvider from "../../src/contextProviders/RightPanelProvider"
import StudyPage from "../../src/modules/studies/StudyPage"
import { CacheKeys } from "../../src/services/types/CacheKeys"
import "../../src/theme/globals.css"
import "@fontsource-variable/inter"

const studyId = "rs03-publication-study"
const executionId = "rs03-calculated-execution"
const period = { start: "2026-01-02", end: "2026-01-06" }

// The SDK operation has a completed calculation and a failed output phase.
// Native rc.124 ProjectRequiredStudyDelivery projects that record onto the
// legacy Study read with this error reason. The run and snapshot share one ID.
const sdkOutcome = { executionStatus: "Completed", responsePhase: "failed" } as const
const run = serialization.JobListItem.parseOrThrow({
  id: executionId,
  definition_id: studyId,
  created_at: Date.UTC(2026, 0, 7),
  execution_type: "study",
  period,
  status: sdkOutcome.responsePhase,
  error_reason:
    "Calculation completed; required text or publication failed. Read the existing execution outputs for details.",
})
const definition = {
  authoringOrigin: "manual",
  name: "RS03 retained study",
  description: "As-run setup preserved after report publication failed.",
  data: { assets: [] },
  source: "# RS03 saved source\nreport_values = (2, 4, 6)\n",
}
const client = new QueryClient({
  defaultOptions: { queries: { enabled: false, staleTime: Infinity, retry: false } },
})
client.setQueryData(CacheKeys.studies.definition(studyId), definition)
client.setQueryData(CacheKeys.studies.runs(studyId), [run])
client.setQueryData(CacheKeys.studies.run(executionId), run)
client.setQueryData(CacheKeys.studies.snapshot(executionId), {
  executionId,
  definitionId: studyId,
  study: definition,
  period,
})

function Fixture() {
  return (
    <main className="flex h-dvh min-w-0 flex-col bg-background-surface-workspace text-text-primary">
      <p className="px-6 py-2 text-body-sm text-text-secondary">
        RS03 engineering fixture · controlled saved run
      </p>
      <div className="flex min-h-0 min-w-0 flex-1 overflow-hidden">
        <div className="min-w-0 flex-1 overflow-auto">
          <Routes>
            <Route path="/studies/:studyId" element={<StudyPage />} />
          </Routes>
        </div>
        <RightPanelSlot />
      </div>
    </main>
  )
}

createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <AuthContext.Provider
      value={{
        status: "unauthenticated",
        refreshSession: async () => false,
        logout: async () => {},
      }}>
      <Tooltip.Provider>
        <MemoryRouter initialEntries={[`/studies/${studyId}?run=${executionId}`]}>
          <RightPanelProvider>
            <Fixture />
          </RightPanelProvider>
        </MemoryRouter>
      </Tooltip.Provider>
    </AuthContext.Provider>
  </QueryClientProvider>
)
