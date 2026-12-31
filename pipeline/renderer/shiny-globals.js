// SPDX-License-Identifier: AGPL-3.0-only
// ShinyScenarioViewer integration; see vendor/shiny-scenario/LICENSE.
// Minimal host constants required by the unmodified upstream dialogue modules.
// No log, choice, chapter, menu or game-state modules are loaded.
const USED_FONT=['Microsoft YaHei','Yu Gothic', 'sans-serif'];
const USED_FONT_SPEAKER=USED_FONT;
const PRODUCER_SPEAKERS=new Set();
const TextCtrl={p:{lock:true,beforePlay:'clear'}};
