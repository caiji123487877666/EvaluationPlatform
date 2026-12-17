(function() {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();

  var radar = echarts.init(document.getElementById('chart-radar'), null, { renderer: 'svg' });
  radar.setOption({
    animation: false,
    color: [accent, accent2, muted],
    tooltip: { appendToBody: true },
    legend: {
      bottom: 0,
      textStyle: { color: muted },
      data: ['模型 A（当前线上）', '模型 B（候选）', '模型 C（候选）']
    },
    radar: {
      indicator: [
        { name: '准确性', max: 5 },
        { name: '指令遵循', max: 5 },
        { name: '格式合规', max: 5 },
        { name: '幻觉控制', max: 5 },
        { name: '响应时延', max: 5 },
        { name: '成本效率', max: 5 }
      ],
      axisName: { color: ink, fontSize: 13 },
      splitLine: { lineStyle: { color: rule } },
      splitArea: { show: false },
      axisLine: { lineStyle: { color: rule } }
    },
    series: [{
      type: 'radar',
      symbolSize: 4,
      data: [
        {
          name: '模型 A（当前线上）',
          value: [3.8, 4.0, 4.5, 3.5, 4.2, 4.0],
          areaStyle: { opacity: 0.12 }
        },
        {
          name: '模型 B（候选）',
          value: [4.4, 4.3, 4.2, 4.1, 3.6, 3.2],
          areaStyle: { opacity: 0.12 }
        },
        {
          name: '模型 C（候选）',
          value: [4.1, 3.9, 4.4, 3.9, 4.5, 4.6],
          areaStyle: { opacity: 0.12 }
        }
      ]
    }]
  });
  window.addEventListener('resize', function() { radar.resize(); });
})();
