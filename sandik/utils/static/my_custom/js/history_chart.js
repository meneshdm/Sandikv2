/* Geçmiş grafiklerinin ortak parçaları ("Borç geçmişim", "Sandıktaki para"): zaman ekseni, yakınlaştırma,
   "Tümünü göster" düğmesi, belirgin sıfır çizgisi. Chart.js 4, Hammer.js ve chartjs-plugin-zoom'dan SONRA yüklenir;
   jQuery ister. Ayrıntı: CLAUDE.md -> "Borç geçmişi". */
(function (window, $) {
  "use strict";

  var DAY_MS = 24 * 60 * 60 * 1000;
  var TR_MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"];
  var MONTH_STEPS = [1, 2, 3, 6, 12, 24, 60];
  var MIN_TICK_WIDTH = 62;

  /* Telefonda grafiğin üstünde dikey kaydırma sayfayı kaydırmaya devam etsin */
  if (window.Hammer) {
    window.Hammer.defaults.touchAction = "pan-y";
  }

  function isoToX(iso) {
    var parts = iso.split("-");
    return Date.UTC(+parts[0], +parts[1] - 1, +parts[2]);
  }

  /* Yatay eksen: noktalar gerçek tarihlerine yerleşir (gün, UTC: yaz saati kayması olmasın), etiketler veri
     noktalarından değil ay başlarından gelir. Aralık 2 ay ya da daha kısaysa ayın 15'i de etiketlenir. Sığmayan ay
     başları takvime oturan adımlarla seyreltilir (2/3/6/12 ayda bir). `dates`: noktaların ISO günleri,
     `startDate`: aralığın ilk günü. */
  function TimeAxis(dates, startDate) {
    var xs = dates.map(isoToX);
    var xMax = xs[xs.length - 1];
    var isShortRange = xMax - isoToX(startDate) <= 62 * DAY_MS;
    /* Eksen ilk noktadan başlar (aylık dilimde ilk nokta ilk ayın sonudur, öncesi boş kalmasın). Kısa aralıkta
       ise aralığın ilk gününden başlar ki ayın 1'i etiketlensin (haftalık dilimin ilk noktası ayın 1'i
       olmayabilir); tek noktalı grafikte de eksenin bir genişliği olur. */
    var xMin = isShortRange || xs.length === 1 ? Math.min(isoToX(startDate), xs[0], xMax - DAY_MS) : xs[0];
    /* Yakınlaştırınca etiketler görünen aralığa göre yeniden seçilir (kısa aralıkta ayın 15'i de) */
    var currentShort = isShortRange;

    function ticksBetween(maxCount, lo, hi) {
      var shortRange = hi - lo <= 62 * DAY_MS;
      currentShort = shortRange;
      var first = new Date(lo);
      var monthIndex = first.getUTCFullYear() * 12 + first.getUTCMonth();
      var monthStarts = [];
      var ticks = [];
      for (; ; monthIndex++) {
        var year = Math.floor(monthIndex / 12);
        var month = monthIndex % 12;
        var monthStart = Date.UTC(year, month, 1);
        if (monthStart > hi) {
          break;
        }
        if (monthStart >= lo) {
          monthStarts.push({value: monthStart, monthIndex: monthIndex});
        }
        if (shortRange) {
          var middle = Date.UTC(year, month, 15);
          if (monthStart >= lo) {
            ticks.push(monthStart);
          }
          if (middle >= lo && middle <= hi) {
            ticks.push(middle);
          }
        }
      }
      if (!shortRange) {
        var step = MONTH_STEPS.filter(function (candidate) {
          return monthStarts.filter(function (m) { return m.monthIndex % candidate === 0; }).length <= maxCount;
        })[0] || MONTH_STEPS[MONTH_STEPS.length - 1];
        ticks = monthStarts.filter(function (m) { return m.monthIndex % step === 0; })
          .map(function (m) { return m.value; });
      }
      /* Aralıkta hiç ay başı/ortası yoksa (birkaç günlük aralık) uçlar etiketlenir */
      return ticks.length ? ticks : [lo, hi];
    }

    function formatTick(value) {
      var day = new Date(value);
      var monthName = TR_MONTHS[day.getUTCMonth()];
      if (currentShort || day.getUTCDate() !== 1) {
        return day.getUTCDate() + " " + monthName;
      }
      return monthName + " " + day.getUTCFullYear();
    }

    this.xs = xs;

    /* Değerler (metin; Decimal) -> Chart.js noktaları */
    this.toPoints = function (values) {
      return values.map(function (value, i) { return {x: xs[i], y: parseFloat(value)}; });
    };

    /* `scales.x` ayarı; her grafiğe ayrı nesne verilir */
    this.scale = function () {
      return {
        type: "linear",
        min: xMin,
        max: xMax,
        afterBuildTicks: function (axis) {
          var maxCount = Math.max(2, Math.floor((axis.width || 300) / MIN_TICK_WIDTH));
          axis.ticks = ticksBetween(maxCount, axis.min, axis.max).map(function (value) { return {value: value}; });
        },
        ticks: {maxRotation: 0, autoSkip: false, callback: formatTick}
      };
    };
  }

  function updateZoomButton(context) {
    var chart = context.chart;
    $(chart.canvas).closest(".history-chart").next(".history-zoom-reset").toggle(chart.isZoomedOrPanned());
    /* Dokunuştan kalan ipucu eski noktayı göstermesin */
    chart.tooltip.setActiveElements([], {x: 0, y: 0});
    chart.update("none");
  }

  /* `plugins.zoom` ayarı (kullanıcı istedi): telefonda iki parmakla yakınlaştırılır, tek parmakla yana kaydırılır
     (dikey kaydırma sayfayı kaydırır); bilgisayarda Ctrl + tekerlek ve sürükleme. Yalnızca yatay eksen; sınır verinin
     aralığı, en az 7 gün. Eklenti yüklenmediyse bu ayar yok sayılır. */
  function zoomOptions() {
    return {
      limits: {x: {min: "original", max: "original", minRange: 7 * DAY_MS}},
      pan: {enabled: true, mode: "x", onPanComplete: updateZoomButton},
      zoom: {wheel: {enabled: true, modifierKey: "ctrl"}, pinch: {enabled: true}, mode: "x",
             onZoomComplete: updateZoomButton}
    };
  }

  /* "Tümünü göster": yakınlaştırmayı sıfırlar; yalnızca yakınlaştırılmış / kaydırılmışken görünür. Grafiğin
     tuvali bir `.history-chart` kutusunun içinde olmalıdır, düğme o kutunun hemen altına eklenir. */
  function addZoomResetButton(chart) {
    if (!chart.resetZoom) {
      return;
    }
    $('<button type="button" class="btn btn-default btn-xs history-zoom-reset">' +
      '<i class="fa fa-search-minus"></i> Tümünü göster</button>')
      .hide()
      .insertAfter($(chart.canvas).closest(".history-chart"))
      .on("click", function () {
        chart.resetZoom();
        $(this).hide();
      });
  }

  /* `scales.y.grid` ayarı: sıfır çizgisi belirgin */
  function zeroLineGrid() {
    return {
      color: function (ctx) { return ctx.tick && ctx.tick.value === 0 ? "#98a6ad" : "rgba(0, 0, 0, 0.06)"; },
      lineWidth: function (ctx) { return ctx.tick && ctx.tick.value === 0 ? 2 : 1; }
    };
  }

  window.HistoryChart = {
    TimeAxis: TimeAxis,
    zoomOptions: zoomOptions,
    addZoomResetButton: addZoomResetButton,
    zeroLineGrid: zeroLineGrid
  };
})(window, window.jQuery);
