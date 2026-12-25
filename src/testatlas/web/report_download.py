"""Bounded same-origin report downloads without rendering response HTML."""

SCRIPT = r"""document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-execution-report]").forEach(link => {
    const status = link.parentElement.querySelector("[data-report-status]");
    let busy = false;
    link.addEventListener("click", async event => {
      event.preventDefault();
      if (busy || !status) return;
      busy = true;
      link.setAttribute("aria-busy", "true");
      link.setAttribute("aria-disabled", "true");
      status.textContent = "Downloading report…";
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const target = new URL(link.href, location.href);
        const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
        const path = new RegExp("^/api/v1/runs/" + uuid + "/executions/" + uuid + "/report$");
        const filename = new RegExp("^testatlas-" + uuid + "-" + uuid + "\\.html$");
        if (target.origin !== location.origin || target.search || target.hash ||
            !path.test(target.pathname) || !filename.test(link.download)) throw new Error();
        const response = await fetch(target.pathname, {
          credentials:"same-origin", cache:"no-store", redirect:"error",
          referrerPolicy:"no-referrer", signal:controller.signal
        });
        const limit = 2 * 1024 * 1024;
        const declared = Number(response.headers.get("Content-Length") || "0");
        if (!response.ok || !response.body || declared > limit ||
            (response.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase() !==
              "text/html") {
          throw new Error();
        }
        const reader = response.body.getReader();
        const chunks = [];
        let bytes = 0;
        while (true) {
          const part = await reader.read();
          if (part.done) break;
          bytes += part.value.byteLength;
          if (bytes > limit) throw new Error();
          chunks.push(part.value);
        }
        if (!bytes) throw new Error();
        const url = URL.createObjectURL(new Blob(chunks, {type:"text/html;charset=utf-8"}));
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = link.download;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
        status.textContent = "Report download started.";
      } catch (_) {
        status.textContent = "Report download unavailable. Refresh and try again.";
      } finally {
        clearTimeout(timer);
        controller.abort();
        busy = false;
        link.removeAttribute("aria-busy");
        link.removeAttribute("aria-disabled");
      }
    });
  });
});"""
