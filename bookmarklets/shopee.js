/**
 * Shopee orders → JSON download.
 * Run on https://shopee.co.id/user/purchase/ while logged in.
 * Output filename: shopee_orders.json
 *
 * To install as a bookmarklet:
 *   1. Open bookmarklets/install.html in your browser.
 *   2. Drag the "📦 Shopee → JSON" link to your bookmark bar.
 *   3. Visit shopee.co.id/user/purchase/ and click the bookmark.
 */
(async () => {
  const CUTOFF = '2025-09-01';
  const cutoffTs = new Date(CUTOFF).getTime() / 1000;

  const orders = [];
  let offset = 0, pages = 0;
  while (pages < 80) {
    const r = await fetch(
      `/api/v4/order/get_all_order_and_checkout_list?_oft=0&limit=20&offset=${offset}`,
      { credentials: 'include' }
    );
    const j = await r.json();
    if (j.error) {
      alert(`Shopee API error ${j.error}: ${j.error_msg || 'unknown'}`);
      return;
    }
    const arr = j.new_data?.order_or_checkout_data || [];
    if (!arr.length) break;
    let oldest = Infinity;
    for (const it of arr) {
      const d = it.order_list_detail;
      const info = d.info_card || {};
      const ship = d.shipping?.tracking_info?.ctime || 0;
      const status = d.status?.status_label?.text || '';
      const items = [];
      const groups = info.product_info?.item_groups
        || info.order_list_cards?.flatMap(c => c.parcel_cards?.flatMap(p => p.product_info?.item_groups || []) || []);
      for (const g of groups || []) {
        for (const x of g.items || []) {
          items.push({
            name: x.name,
            variation: x.model_name || '',
            qty: x.amount,
            price: (x.order_price || x.item_price) / 100000,
          });
        }
      }
      orders.push({
        order_id: String(info.order_id),
        shop: info.order_list_cards?.[0]?.shop_info?.shop_name || '',
        items,
        subtotal: (info.subtotal || 0) / 100000,
        total: (info.final_total || 0) / 100000,
        status,
        ship_date: ship ? new Date(ship * 1000).toISOString().slice(0, 10) : null,
        ship_ts: ship,
      });
      if (ship && ship < oldest) oldest = ship;
    }
    pages++;
    offset = j.new_data?.next_offset ?? offset + arr.length;
    if (oldest !== Infinity && oldest < cutoffTs) break;
    if (!j.new_data?.next_offset || arr.length < 20) break;
    await new Promise(r => setTimeout(r, 200));
  }

  const payload = {
    scraped_at: new Date().toISOString(),
    source: 'shopee',
    count: orders.length,
    orders,
  };
  const filename = 'shopee_orders.json';
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  alert(`✓ Downloaded ${filename} (${orders.length} orders).\nMove it to data/marketplace/ in the project.`);
})();
