// Synthetic demo business: polymer-based packaging, made to order for B2B (food, pharma, FMCG).
export const SECTORS = ['Manufacturing', 'Trading', 'Retail', 'Services', 'Agriculture']
export const LANGS = ['English', 'हिन्दी', 'ଓଡ଼ିଆ']

export const OPERATIONS = {
  'Supply chain': {
    summary: 'Two of your three polymer suppliers ship by road through areas with heavy rain forecast.',
    columns: ['Supplier', 'Material', 'Lead time', 'Status'],
    rows: [
      ['Kalinga Polymers', 'HDPE granules', '5 days', 'Rain risk'],
      ['Utkal Petrochem', 'PP granules', '7 days', 'Rain risk'],
      ['Bhadrak Resins', 'PET resin', '4 days', 'Normal'],
    ],
  },
  Warehouse: {
    summary: 'HDPE granules will run out in about 18 days at the current production rate.',
    columns: ['Material', 'In stock', 'Daily use', 'Lasts'],
    rows: [
      ['HDPE granules', '9,000 kg', '500 kg', '18 days'],
      ['PP granules', '14,000 kg', '400 kg', '35 days'],
      ['PET resin', '6,500 kg', '250 kg', '26 days'],
    ],
  },
  Production: {
    summary: 'Line 2 is fully booked until mid-December. Line 1 has room for one more batch.',
    columns: ['Line', 'Making', 'Booked until', 'Load'],
    rows: [
      ['Line 1', 'Food-grade pouches', '9 Dec', '70%'],
      ['Line 2', 'Pharma blister film', '15 Dec', '100%'],
      ['Line 3', 'FMCG wrappers', '12 Dec', '85%'],
    ],
  },
  Orders: {
    summary: 'Your largest recurring order is due in 25 days, seven days after HDPE could run out.',
    columns: ['Customer', 'Product', 'Due in', 'Value'],
    rows: [
      ['Sundari Foods', 'Food-grade pouches', '25 days', '₹8.4 L'],
      ['Meditrust Distributors', 'Blister film', '14 days', '₹5.1 L'],
      ['Gram FMCG', 'Wrappers', '31 days', '₹3.7 L'],
    ],
  },
}

export const ALERT = {
  title: 'HDPE may run out before your next big order',
  level: 'Needs a decision this week',
  happening: [
    'HDPE stock lasts about 18 days. Sundari Foods’ order is due in 25 days.',
    'Petrochemical feedstock prices rose this week, so HDPE is likely to cost more.',
    'Heavy rain is forecast near two of your suppliers’ delivery routes.',
  ],
  means: ['Production could stop for about 7 days', 'Rush buying later could cost around ₹46,000 more', '₹8.4 L of orders are exposed to delay'],
  evidence: [
    ['Your inventory and order records', 'Confirmed'],
    ['Feedstock price change', 'Corroborated by 3 sources'],
    ['Rain forecast on supplier routes', 'Forecast, may change'],
  ],
  options: [
    { id: 'buy-now', name: 'Buy 6,000 kg now from Bhadrak Resins', note: 'Costs about ₹1.2 L more cash today, avoids the stockout.', pick: true },
    { id: 'split', name: 'Split the order between two suppliers', note: 'Lowers delivery risk, slightly higher price per kg.' },
    { id: 'wait', name: 'Wait and review in 5 days', note: 'Keeps cash free, but price and rain risk both rise.' },
  ],
}

export const FEED = { version: 'Morning briefing, 28 Nov', sources: 14, mode: 'Shared feed' }

export const STATS = [
  { label: 'HDPE cover', value: '18 days', tone: 'warn' },
  { label: 'Open orders', value: '₹17.2 L', tone: '' },
  { label: 'Suppliers at risk', value: '2 of 3', tone: 'warn' },
]
export const SIGNALS = [
  { tag: 'Prepare', tone: 'amber', title: 'Proposed food-packaging labelling rule', note: 'May affect Sundari Foods pouches. Expected in about 90 days.' },
  { tag: 'Opportunity', tone: 'green', title: 'New food-processing unit planned near Bhubaneswar', note: 'Could add packaging demand from 2027.' },
  { tag: 'Good to know', tone: 'grey', title: 'Freight rates steady on your main routes', note: 'No change to transport cost this week.' },
]
export const FLOW = [
  { key: 'Supply chain', count: '3 suppliers', state: 'warn' },
  { key: 'Warehouse', count: '3 materials', state: 'warn' },
  { key: 'Production', count: '3 lines', state: 'ok' },
  { key: 'Orders', count: '3 open', state: 'ok' },
]
export const RECORDS = [
  { key: 'Inventory', file: 'stock_nov.xlsx', state: 'Imported' },
  { key: 'Suppliers', file: 'suppliers.csv', state: 'Imported' },
  { key: 'Customer orders', file: 'orders_q4.xlsx', state: 'Imported' },
  { key: 'Bill of materials', file: '', state: 'Missing' },
  { key: 'Production plan', file: '', state: 'Missing' },
  { key: 'Supplier quotes', file: '', state: 'Missing' },
]
export const ASK_PROMPTS = {
  'What happens if I do nothing?': 'HDPE runs out in about 18 days. Line 1 and Line 3 stop for roughly 7 days before Sundari Foods’ order is due, and a rush purchase would cost around ₹46,000 more.',
  'Which supplier is safest this month?': 'Bhadrak Resins. Its route avoids the forecast rain and its lead time is 4 days. The other two suppliers both have rain exposure.',
  'How much HDPE should I order?': 'About 6,000 kg covers confirmed orders for 30 days, assuming 500 kg per day. Check this against your cash before you commit.',
}
