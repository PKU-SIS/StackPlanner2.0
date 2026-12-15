import { expect, test } from "@playwright/test";

import {
  handleRunStream,
  MOCK_THREAD_ID,
  mockLangGraphAPI,
} from "./utils/mock-api";

test("report delivery folds draft cards while keeping the final download visible", async ({
  page,
}) => {
  const final = "/mnt/user-data/outputs/report/r1/final/report-1.md";
  const drafts = Array.from(
    { length: 17 },
    (_, index) =>
      `/mnt/user-data/outputs/report/r1/drafts/n${index + 1}/d${index + 1}.md`,
  );
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        messages: [
          { id: "h1", type: "human", content: "Generate report" },
          {
            id: "a1",
            type: "ai",
            content: "Report delivered",
            tool_calls: [
              {
                id: "present-report",
                name: "present_files",
                args: { filepaths: [...drafts, final] },
              },
            ],
          },
        ],
      },
    ],
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("report-1.md", { exact: true })).toBeVisible();
  await expect(page.getByText("d1.md", { exact: true })).not.toBeVisible();
  await expect(
    page.getByText("Drafts and supporting files (17)"),
  ).toBeVisible();
  await page.getByText("Drafts and supporting files (17)").click();
  await expect(page.getByText("d1.md", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("d17.md", { exact: true })).not.toBeVisible();
  await expect(page.getByText("report-1.md", { exact: true })).toBeVisible();
});

test("each accepted report turn shows its own red and green changes after refresh", async ({
  page,
}) => {
  test.setTimeout(90000);
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Edited report",
        messages: [
          { id: "h1", type: "human", content: "Generate report" },
          { id: "a1", type: "ai", content: "Original report delivered" },
          { id: "h2", type: "human", content: "First edit" },
          { id: "a2", type: "ai", content: "Report 2 delivered" },
          { id: "h3", type: "human", content: "Second edit" },
          { id: "a3", type: "ai", content: "Report 3 delivered" },
        ],
      },
    ],
  });
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({ json: { report_view: null } }),
  );
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({
      json: {
        available: true,
        binding: { enabled: true, report_id: "r3" },
        head_version_id: "t0003",
        active_version_id: "t0003",
        active_final_path: "/mnt/user-data/outputs/report/r3/final/report-3.md",
        versions: [
          {
            version_id: "t0001",
            report_id: "r1",
            is_active: false,
            is_head: false,
          },
          {
            version_id: "t0002",
            report_id: "r2",
            base_version_id: "t0001",
            message_id: "h2",
            is_active: false,
            is_head: false,
          },
          {
            version_id: "t0003",
            report_id: "r3",
            base_version_id: "t0002",
            message_id: "h3",
            is_active: true,
            is_head: true,
          },
        ],
        current_turn: null,
      },
    }),
  );
  await page.route(
    "**/api/threads/*/report-dialogue/diff?version_id=*",
    (route) =>
      route.fulfill({
        json: {
          base_version_id: route.request().url().includes("t0002")
            ? "t0001"
            : "t0002",
          version_id: route.request().url().includes("t0002")
            ? "t0002"
            : "t0003",
          base_sha256: "old",
          sha256: "new",
          added_lines: 1,
          removed_lines: 1,
          lines: [
            "--- t0001",
            "+++ t0002",
            "@@ -1 +1 @@",
            "-Old paragraph",
            "+New paragraph",
            `+${"A".repeat(320)}`,
          ],
        },
      }),
  );
  await page.setViewportSize({ width: 420, height: 800 });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByTestId("report-diff-t0001")).toHaveCount(0);
  await expect(
    page
      .getByTestId("report-dialogue-control")
      .getByRole("button", { name: /View report changes/ }),
  ).toHaveCount(0);
  await expect(page.getByTestId("report-diff-t0002")).toBeVisible();
  await expect(page.getByTestId("report-diff-t0003")).toBeVisible();
  await page
    .getByTestId("report-diff-t0002")
    .getByRole("button", { name: /View report changes/ })
    .click();
  const diff = page.getByTestId("report-body-diff");
  await expect(diff.getByText("-Old paragraph")).toHaveClass(/text-red/);
  await expect(diff.getByText("+New paragraph")).toHaveClass(/text-emerald/);
  const body = diff.getByRole("region", { name: "Report body diff" });
  await expect
    .poll(() =>
      body.evaluate(
        (element) => element.scrollWidth <= element.clientWidth + 1,
      ),
    )
    .toBe(true);
  await page.reload();
  await page
    .getByTestId("report-diff-t0003")
    .getByRole("button", { name: /View report changes/ })
    .click();
  await expect(
    page.getByTestId("report-body-diff").getByText("+New paragraph"),
  ).toBeVisible();
});

test("report opt-in is explicit through actual composer submission", async ({
  page,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Accepted report",
        messages: [
          { id: "origin-human", type: "human", content: "Generate report" },
          {
            id: "origin-ai",
            type: "ai",
            content: "Original report delivered.",
          },
        ],
      },
    ],
  });
  let current: Record<string, unknown> | null = null;
  const submitted: Array<Record<string, unknown>> = [];
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({ json: { report_view: null } }),
  );
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({
      json: {
        available: true,
        binding: { enabled: true, report_id: "r1" },
        head_version_id: "t0001",
        active_version_id: "t0001",
        versions: [
          {
            version_id: "t0001",
            report_id: "r1",
            is_active: true,
            is_head: true,
          },
        ],
        current_turn: current,
      },
    }),
  );
  await page.route("**/runs/stream", (route) => {
    const body = route.request().postDataJSON() as {
      input: { messages: Array<Record<string, unknown>> };
    };
    const message = body.input.messages.at(-1)!;
    submitted.push(message);
    current = {
      message_id: message.id,
      status: "accepted",
      native_delivery_created: true,
      response_only: false,
    };
    return handleRunStream(route);
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const checkbox = page.getByRole("checkbox", { name: "Continue this report" });
  await expect(checkbox).toBeVisible({ timeout: 60000 });
  await expect(checkbox).not.toBeChecked();
  const input = page.getByPlaceholder(/how can i assist you/i);
  await input.fill("An ordinary question");
  await input.press("Enter");
  await expect.poll(() => submitted.length).toBe(1);
  expect(
    (submitted[0]!.additional_kwargs as Record<string, unknown>)
      ?.report_dialogue,
  ).toBeUndefined();
  await expect(checkbox).toBeEnabled();
  await checkbox.check();
  await input.fill("Only change one sentence in chapter two");
  await input.press("Enter");
  await expect.poll(() => submitted.length).toBe(2);
  expect(submitted[1]!.id).toEqual(expect.any(String));
  expect(
    (submitted[1]!.additional_kwargs as Record<string, unknown>)
      .report_dialogue,
  ).toEqual({ enabled: true, report_id: "r1" });
  await expect(
    page.getByText("New version delivered", { exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("dialogue-delivered.png"),
    fullPage: true,
  });
  await page.reload();
  await expect(checkbox).not.toBeChecked();
  expect(errors).toEqual([]);
});

test("non-delivery outcomes show active version and never claim a new delivery", async ({
  page,
}, testInfo) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Report outcomes",
        messages: [
          { id: "h1", type: "human", content: "Continue report" },
          { id: "a1", type: "ai", content: "Turn outcome" },
        ],
      },
    ],
  });
  let status = "failed";
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({ json: { report_view: null } }),
  );
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({
      json: {
        available: true,
        binding: { enabled: true, report_id: "r1" },
        head_version_id: "t0002",
        active_version_id: "t0001",
        versions: [
          {
            version_id: "t0001",
            report_id: "r1",
            is_active: true,
            is_head: false,
          },
          {
            version_id: "t0002",
            report_id: "r2",
            is_active: false,
            is_head: true,
          },
        ],
        current_turn: {
          message_id: "h1",
          status,
          native_delivery_created: false,
          response_only: false,
        },
      },
    }),
  );
  for (const [next, label] of [
    ["failed", "Turn failed; previous version preserved"],
    ["cancelled", "Turn cancelled; previous version preserved"],
    ["read_only", "Answer archived; no new version"],
    ["exact_reuse", "Selected version restored"],
  ]) {
    status = next!;
    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
    const control = page.getByTestId("report-dialogue-control");
    await expect(control.getByText(label!, { exact: true })).toBeVisible({
      timeout: 60000,
    });
    await expect(control).not.toContainText("New version delivered");
    await expect(control).toContainText("Current version 1");
  }
  await page.screenshot({
    path: testInfo.outputPath("dialogue-restored.png"),
    fullPage: true,
  });
});

test("report snapshot files stay behind the existing view action", async ({
  page,
}) => {
  const runId = "report-archive-run";
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Report archive",
        messages: [
          {
            id: "archive-h",
            type: "human",
            content: "Edit one cell",
            run_id: runId,
          },
          {
            id: "archive-ai",
            type: "ai",
            content: "Only one cell was updated.",
            run_id: runId,
          },
        ],
      },
    ],
  });
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({ json: { available: false } }),
  );
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({ json: { report_view: null } }),
  );
  await page.route(
    `**/api/threads/*/runs/${runId}/workspace-changes?*`,
    (route) =>
      route.fulfill({
        json: {
          available: true,
          version: 1,
          summary: {
            created: 3,
            modified: 0,
            deleted: 0,
            additions: 3,
            deletions: 0,
            truncated: false,
          },
          limits: {},
          files: [
            "outputs/report/r39/materials/source.md",
            "outputs/report/current.json",
            "outputs/sp/outline/revision.json",
            "outputs/sp/research_observation/summary.json",
            "/mnt/user-data/outputs/report/r2/final/report.md",
          ].map((path) => ({
            path,
            root: "outputs",
            status: "created",
            binary: false,
            sensitive: false,
            size_before: null,
            size_after: 10,
            sha256_before: null,
            sha256_after: "hash",
            diff: "",
            diff_truncated: false,
            diff_unavailable_reason: null,
            additions: 1,
            deletions: 0,
          })),
        },
      }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByText("Report files", { exact: true })).toBeVisible({
    timeout: 60000,
  });
  await expect(page.getByText(/source\.md/)).toHaveCount(0);
  await expect(page.getByText(/revision\.json/)).toHaveCount(0);
  await page.getByRole("button", { name: "View changes", exact: true }).click();
  await expect(
    page
      .getByRole("dialog")
      .getByText(/source\.md/)
      .first(),
  ).toBeVisible();
});

test("an imported report with no chat does not show inherited chapter progress", async ({
  page,
}) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Imported report",
        messages: [],
      },
    ],
  });
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({
      json: {
        report_view: {
          status: "delivered",
          report_id: "r4",
          writer_pipeline: {
            max_concurrent: 3,
            nodes: [
              {
                node_id: "n1",
                title: "Old chapter",
                status: "completed",
                task_id: "old-writer",
                run_id: "old-run",
              },
            ],
          },
        },
      },
    }),
  );
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({
      json: {
        available: true,
        binding: { enabled: true, report_id: "r4" },
        head_version_id: "t0002",
        active_version_id: "t0002",
        versions: [
          {
            version_id: "t0002",
            report_id: "r4",
            is_active: true,
            is_head: true,
          },
        ],
        current_turn: null,
      },
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByTestId("report-dialogue-control")).toBeVisible();
  await expect(page.getByTestId("report-writer-pipeline")).toHaveCount(0);
});

test("bound report steps name the actual delegated roles", async ({ page }) => {
  mockLangGraphAPI(page, {
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Report role visibility",
        messages: [
          {
            id: "report-human",
            type: "human",
            content: "Edit and check the report",
            additional_kwargs: {
              report_dialogue: { enabled: true, report_id: "r1" },
            },
          },
          {
            id: "report-delegates",
            type: "ai",
            content: "",
            tool_calls: [
              {
                id: "writer-call",
                name: "sp_delegate",
                args: { target_agent: "reporter", task: "Revise section 2.2" },
                type: "tool_call",
              },
              {
                id: "research-call",
                name: "sp_delegate",
                args: { target_agent: "researcher", task: "Check a source" },
                type: "tool_call",
              },
            ],
          },
          {
            id: "report-final",
            type: "ai",
            content: "Report delivered.",
          },
        ],
      },
    ],
  });
  await page.route("**/api/threads/*/report-dialogue", (route) =>
    route.fulfill({ json: { available: false } }),
  );
  await page.route("**/api/threads/*/report-view", (route) =>
    route.fulfill({ json: { report_view: null } }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await expect(page.getByTestId("report-role-summary")).toContainText(
    "Writer → Researcher",
  );
});
