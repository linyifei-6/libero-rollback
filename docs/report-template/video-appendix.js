/* video-appendix.js — 无外部依赖的 §13 视频筛选与展开/折叠 */
(function () {
  var bar = document.querySelector('.vfilter-bar');
  if (!bar) return;
  var cards = Array.prototype.slice.call(document.querySelectorAll('.vcase'));
  var count = document.getElementById('vcount');

  function apply(btn) {
    var key = btn.dataset.key;
    var val = btn.dataset.value;
    var shown = 0;
    cards.forEach(function (card) {
      var show = key === 'all' || card.dataset[key] === val;
      card.hidden = !show;
      if (show) shown++;
    });
    Array.prototype.forEach.call(bar.querySelectorAll('.vfilter'), function (b) {
      if (b.dataset.key) b.classList.toggle('active', b === btn);
    });
    if (count) count.textContent = '当前显示 ' + shown + ' / ' + cards.length + ' 个 case';
  }

  bar.addEventListener('click', function (event) {
    var btn = event.target.closest ? event.target.closest('.vfilter') : null;
    if (btn && btn.dataset.key) apply(btn);
  });

  var expand = document.getElementById('vexpand');
  var collapse = document.getElementById('vcollapse');
  if (expand) expand.addEventListener('click', function () {
    cards.forEach(function (c) { if (!c.hidden) c.open = true; });
  });
  if (collapse) collapse.addEventListener('click', function () {
    cards.forEach(function (c) { c.open = false; });
  });

  var first = bar.querySelector('.vfilter[data-key]');
  if (first) apply(first);
})();
