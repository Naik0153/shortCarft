(function () {
  const host = (window.location && window.location.hostname) || "";
  const isLocal = host === "127.0.0.1" || host === "localhost" || host === "";
  const API_BASE = isLocal ? "" : "https://shortcarft.onrender.com";
  window.SHORTCRAFT_API_BASE = API_BASE;
  if (!API_BASE) return;

  function prefixApiUrls(val) {
    if (typeof val === "string") {
      return val.startsWith("/api/") ? API_BASE + val : val;
    }
    if (Array.isArray(val)) {
      return val.map(prefixApiUrls);
    }
    if (val && typeof val === "object") {
      const out = {};
      for (const [k, v] of Object.entries(val)) {
        out[k] = prefixApiUrls(v);
      }
      return out;
    }
    return val;
  }

  const origFetch = window.fetch.bind(window);
  // Wake Render free-tier backend as soon as page opens
  origFetch(API_BASE + "/api/health").catch(function () {});

  window.fetch = async function (input, init) {
    let target = input;
    if (typeof input === "string" && input.startsWith("/api/")) {
      target = API_BASE + input;
    }
    const isApi = typeof target === "string" && target.startsWith(API_BASE + "/api/");
    let resp;
    try {
      resp = await origFetch(target, init);
      if (isApi && (resp.status === 502 || resp.status === 503 || resp.status === 504)) {
        await new Promise((r) => setTimeout(r, 1500));
        resp = await origFetch(target, init);
      }
    } catch (err) {
      if (!isApi || (init && init.signal && init.signal.aborted)) throw err;
      await new Promise((r) => setTimeout(r, 1500));
      resp = await origFetch(target, init);
    }
    const origJson = resp.json.bind(resp);
    resp.json = async function () {
      const parsed = await origJson();
      return prefixApiUrls(parsed);
    };
    return resp;
  };
})();
