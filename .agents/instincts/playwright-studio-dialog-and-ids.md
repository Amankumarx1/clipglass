---
id: playwright-studio-dialog-and-ids
trigger: "when writing Playwright E2E assertions across Audio Studio and Auto Clip modals"
confidence: 0.85
domain: "testing"
scope: project
project_name: "clipglass"
---
# Handle Confirmation Dialogs and Modal Scope in Studio E2E Tests

## Rule
Switching Audio Studio from Custom back to Auto triggers `window.confirm(...)`; headless Playwright cancels dialogs unless `page.on("dialog", lambda d: d.accept())` is registered. Also scope selectors like `#autoEffectsPanel #autoSearchInput` explicitly and ensure `.side-dock` tests run `#dockEq` drawer assertions on `base.html` routes rather than standalone landing `/`.
