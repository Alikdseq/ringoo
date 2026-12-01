(function () {
  function toggleDayFields(daily) {
    var dayKeys = [
      'monday',
      'tuesday',
      'wednesday',
      'thursday',
      'friday',
      'saturday',
      'sunday',
    ];
    dayKeys.forEach(function (day) {
      ['enabled', 'open', 'close'].forEach(function (suffix) {
        var el = document.getElementById('id_' + day + '_' + suffix);
        if (!el) return;
        var row = el.closest('.form-row') || el.closest('.fieldBox') || el.parentElement;
        if (row) {
          row.style.display = daily ? 'none' : '';
        }
      });
    });
  }

  function init() {
    var daily = document.getElementById('id_schedule_daily');
    if (!daily) return;
    var apply = function () {
      toggleDayFields(!!daily.checked);
    };
    daily.addEventListener('change', apply);
    apply();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
