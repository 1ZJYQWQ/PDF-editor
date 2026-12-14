const RULE_ID = 1;

async function installRule() {
  const viewer = chrome.runtime.getURL("viewer.html");
  const rule = {
    id: RULE_ID,
    priority: 1,
    action: {
      type: "redirect",
      redirect: { regexSubstitution: viewer + "?file=\\0" },
    },
    condition: {

      resourceTypes: ["main_frame"],

      regexFilter: "^(https?://[^?#]+\\.pdf)([?#].*)?$",
      isUrlFilterCaseSensitive: false,
    },
  };
  const old = await chrome.declarativeNetRequest.getDynamicRules();
  const keep = old.filter((r) => r.id !== RULE_ID);
  await chrome.declarativeNetRequest.updateDynamicRules({
    removeRuleIds: old.map((r) => r.id),
    addRules: keep.concat(rule),
  });
}

chrome.runtime.onInstalled.addListener(() => {
  installRule().catch((e) => console.error("装接管规则失败", e));
});
chrome.runtime.onStartup.addListener(() => {
  installRule().catch((e) => console.error("恢复接管规则失败", e));
});
