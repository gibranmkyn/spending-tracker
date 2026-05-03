/**
 * Tokopedia orders → JSON download.
 * Run on https://www.tokopedia.com/order-list while logged in.
 * Output filename: tokopedia_orders.json
 *
 * Uses the page's own GraphQL fetch context, so all CSRF/akamai/anti-bot
 * tokens are valid.
 */
(async () => {
  const CUTOFF = '2025-09-01';
  const cutoffMs = new Date(CUTOFF).getTime();

  const QUERY = "query GetOrderHistory($Page: Int!, $Limit: Int!) {\n" +
    "  uohOrders(input: {UUID: \"\", VerticalID: \"\", VerticalCategory: \"\", Status: \"\", " +
    "SearchableText: \"\", CreateTime: \"\", CreateTimeStart: \"\", CreateTimeEnd: \"\", " +
    "Page: $Page, Limit: $Limit, SortBy: \"\", IsSortAsc: false}) {\n" +
    "    orders {\n" +
    "      orderUUID verticalCategory status createTime\n" +
    "      metadata {\n" +
    "        paymentDateStr\n" +
    "        detailURL { webURL __typename }\n" +
    "        totalPrice { value __typename }\n" +
    "        products { title __typename }\n" +
    "        status { label __typename }\n" +
    "        __typename\n" +
    "      }\n" +
    "      __typename\n" +
    "    }\n" +
    "    totalOrders __typename\n" +
    "  }\n" +
    "}";

  const parseRp = s => parseInt(String(s || '').replace(/[^\d]/g, '')) || 0;
  const orders = [];
  let pageNum = 1;

  while (pageNum <= 80) {
    // Use page-relative URL so the request inherits all the page's headers
    // (akamai, csrf, x-tkpd-*, bd-device-id) automatically.
    const r = await fetch('https://gql.tokopedia.com/graphql/GetOrderHistory', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'content-type': 'application/json',
        'accept': '*/*',
        'x-source': 'tokopedia-lite',
        'x-tkpd-lite-service': 'zeus',
        'x-device': 'desktop',
        'x-price-center': 'true',
      },
      body: JSON.stringify([{
        operationName: 'GetOrderHistory',
        variables: { Page: pageNum, Limit: 10 },
        query: QUERY,
      }]),
    });
    if (!r.ok) {
      alert(`Tokopedia HTTP ${r.status} on page ${pageNum}. Stopping with ${orders.length} orders so far.`);
      break;
    }
    const j = await r.json();
    const arr = j[0]?.data?.uohOrders?.orders || [];
    if (!arr.length) break;
    let oldestMs = Infinity;
    for (const o of arr) {
      const ms = o.createTime ? new Date(o.createTime).getTime() : 0;
      orders.push({
        order_id: o.orderUUID,
        vertical: o.verticalCategory,
        status: o.metadata?.status?.label || o.status,
        payment_date_str: o.metadata?.paymentDateStr,
        create_iso: o.createTime,
        create_date: ms ? new Date(ms).toISOString().slice(0, 10) : null,
        total: parseRp(o.metadata?.totalPrice?.value),
        title: o.metadata?.products?.[0]?.title || '',
        all_titles: (o.metadata?.products || []).map(p => p.title),
        url: o.metadata?.detailURL?.webURL || '',
      });
      if (ms && ms < oldestMs) oldestMs = ms;
    }
    pageNum++;
    if (oldestMs !== Infinity && oldestMs < cutoffMs) break;
    await new Promise(r => setTimeout(r, 200));
  }

  const payload = {
    scraped_at: new Date().toISOString(),
    source: 'tokopedia',
    count: orders.length,
    orders,
  };
  const filename = 'tokopedia_orders.json';
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  alert(`✓ Downloaded ${filename} (${orders.length} orders).\nMove it to data/marketplace/.`);
})();
