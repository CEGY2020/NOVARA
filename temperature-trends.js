(function () {
  function queryParam(name, fallback) {
    try {
      var params = new URLSearchParams(window.location.search || "");
      var fromQuery = (params.get(name) || "").trim();
      if (fromQuery) return fromQuery;
    } catch (err) {
      /* ignore */
    }
    return fallback || "";
  }

  var SITE_ID = queryParam("siteId", "");
  var SYSTEM_ID = queryParam("systemId", "");
  var chart = null;
  var lang = "en";
  function tr(en, es) { return lang === "es" ? es : en; }
  function localize() {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-es]").forEach(function(el) {
      if (!el.dataset.en) el.dataset.en = el.textContent;
      el.textContent = tr(el.dataset.en, el.dataset.es);
    });
    canvas.setAttribute("aria-label", tr("Temperature trends chart", "Gráfico de temperaturas"));
  }
  var statusEl = document.getElementById("system-last-update");
  var chartStatusEl = document.getElementById("chart-status");
  var canvas = document.getElementById("temperature-trends-chart");
  var rangeButtons = document.querySelectorAll(".range-btn[data-days]");

  if (!canvas || typeof Chart === "undefined") {
    return;
  }

  function setChartStatus(message, isError) {
    if (!chartStatusEl) return;
    chartStatusEl.textContent = message || "";
    chartStatusEl.classList.toggle("is-error", Boolean(isError));
  }

  function formatLastUpdate(iso) {
    if (!iso) return tr("No readings in range","Sin lecturas en el período");
    var date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleString(lang === "es" ? "es-US" : "en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function relativeFromNow(iso) {
    if (!iso) return "—";
    var date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    var diffMs = Date.now() - date.getTime();
    if (diffMs < 0) return "just now";
    var minutes = Math.floor(diffMs / 60000);
    if (minutes < 1) return "just now";
    if (minutes < 60) return minutes + (minutes === 1 ? " minute ago" : " minutes ago");
    var hours = Math.floor(minutes / 60);
    if (hours < 48) return hours + (hours === 1 ? " hour ago" : " hours ago");
    var days = Math.floor(hours / 24);
    return days + (days === 1 ? " day ago" : " days ago");
  }

  function renderChart(points) {
    var labels = points.map(function (p) {
      return p.t;
    });
    var supply = points.map(function (p) {
      return p.t1;
    });
    var ret = points.map(function (p) {
      return p.t2;
    });

    if (chart) {
      chart.data.labels = labels;
      chart.data.datasets[0].data = supply;
      chart.data.datasets[1].data = ret;
      if (chart.resetZoom) chart.resetZoom();
      chart.update("none");
      return;
    }

    chart = new Chart(canvas.getContext("2d"), {
      type: "line",
      data: {
        labels: labels,
        datasets: [
          {
            label: tr("Supply (T1) °F","Suministro (T1) °F"),
            data: supply,
            borderColor: "#1785ad",
            backgroundColor: "rgba(23, 133, 173, 0.12)",
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 4,
            tension: 0.25,
            fill: false,
          },
          {
            label: tr("Return (T2) °F","Retorno (T2) °F"),
            data: ret,
            borderColor: "#d97706",
            backgroundColor: "rgba(217, 119, 6, 0.10)",
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 4,
            tension: 0.25,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: "index",
          intersect: false,
        },
        plugins: {
          legend: {
            position: "top",
            align: "end",
            labels: {
              boxWidth: 12,
              boxHeight: 12,
              usePointStyle: true,
              pointStyle: "circle",
            },
          },
          tooltip: {
            callbacks: {
              title: function (items) {
                if (!items.length) return "";
                return formatLastUpdate(items[0].label);
              },
              label: function (item) {
                var value = item.parsed.y;
                if (value == null) return item.dataset.label + ": —";
                return item.dataset.label + ": " + Number(value).toFixed(1) + " °F";
              },
            },
          },
          zoom: {
            pan: { enabled: true, mode: "x" },
            zoom: {
              drag: {
                enabled: true,
                backgroundColor: "rgba(23,133,173,0.18)",
              },
              wheel: { enabled: true },
              pinch: { enabled: true },
              mode: "x",
            },
          },
        },
        scales: {
          x: {
            ticks: {
              maxTicksLimit: 8,
              callback: function (value) {
                var label = this.getLabelForValue(value);
                var date = new Date(label);
                if (Number.isNaN(date.getTime())) return label;
                return date.toLocaleString(lang === "es" ? "es-US" : "en-US", {
                  month: "short",
                  day: "numeric",
                  hour: "numeric",
                });
              },
            },
            grid: {
              color: "rgba(15, 45, 58, 0.06)",
            },
          },
          y: {
            title: {
              display: true,
              text: tr("Temperature (°F)","Temperatura (°F)"),
            },
            grid: {
              color: "rgba(15, 45, 58, 0.08)",
            },
          },
        },
      },
    });
  }

  function loadReadings(days) {
    setChartStatus(tr("Loading readings…","Cargando lecturas…"), false);
    rangeButtons.forEach(function (btn) {
      btn.disabled = true;
    });

    var api = window.NovaraApi;
    var request = Promise.resolve().then(function () {
      if (!SITE_ID || !SYSTEM_ID || !api || !window.NovaraAuth || !NovaraAuth.getToken())
        throw new Error("Sign in and select an assigned system.");
      return api.getSession().then(function (session) {
        lang = session.user && session.user.language === "es" ? "es" : "en";
        localize();
        return Promise.all([api.getSites(), api.getSystems()]);
      }).then(function (results) {
        var site = (results[0].sites || []).find(function(s){return s.siteId === SITE_ID;});
        var system = (results[1].systems || []).find(function(s){return s.siteId === SITE_ID && s.systemId === SYSTEM_ID;});
        if (!site || !system) throw new Error("System access unavailable.");
        var heading = document.querySelector(".page-panel h3");
        if (heading) heading.textContent = (site.siteName || site.name || site.siteId) + " — " + (system.systemName || system.systemId);
        var selected = document.getElementById("selected-site");
        if (selected) selected.textContent = site.siteId;
        var condition = document.querySelector(".detail-meta span");
        if (condition) condition.textContent = /offline/i.test(system.status || "") ? tr("Offline — recorded status","Fuera de línea — estado registrado") : tr("Equipment operation unverified","Funcionamiento sin verificar");
        return api.getReadings(SITE_ID, days, SYSTEM_ID);
      });
    });

    return request
      .then(function (data) {
        var points = (data && data.points) || [];
        if (statusEl) {
          statusEl.textContent = formatLastUpdate(data.lastUpdate);
          statusEl.title = data.lastUpdate ? formatLastUpdate(data.lastUpdate) : "";
        }
        renderChart(points);
        var scopeLabel =
          "SiteID " + SITE_ID + (SYSTEM_ID ? " · SystemID " + SYSTEM_ID : "");
        if (!points.length) {
          setChartStatus(
            tr("No readings found for ","Sin lecturas para ") + scopeLabel + tr(" in this range."," en este período."),
            false
          );
        } else {
          setChartStatus(
            points.length +
              " "+tr("points","lecturas")+" · " +
              scopeLabel +
              " · " + tr("last ","últimos ") + days + tr(" days"," días"),
            false
          );
        }
      })
      .catch(function (err) {
        renderChart([]);
        setChartStatus(tr("Unable to load authorized readings","No se pudieron cargar las lecturas autorizadas"), true);
        if (statusEl) {
          statusEl.textContent = tr("Unavailable","No disponible");
          statusEl.title = "";
        }
      })
      .finally(function () {
        rangeButtons.forEach(function (btn) {
          btn.disabled = false;
        });
      });
  }

  function activeDays() {
    var active = document.querySelector(".range-btn.active");
    return active ? Number(active.getAttribute("data-days")) || 7 : 7;
  }

  rangeButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      rangeButtons.forEach(function (b) {
        b.classList.remove("active");
      });
      btn.classList.add("active");
      loadReadings(Number(btn.getAttribute("data-days")) || 7);
    });
  });

  var resetBtn = document.getElementById("chart-reset-zoom");
  if (resetBtn) {
    resetBtn.addEventListener("click", function () {
      if (chart && chart.resetZoom) chart.resetZoom();
    });
  }

  loadReadings(activeDays());
})();
