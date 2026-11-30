const BGMintsView = {
  props: ["refreshKey"],
  data() {
    return {
      rows: [],
      flags: [],
      error: '',
      note: '',
      filter: '',
      threshold: 'high',
    };
  },
  computed: {
    // 风险旗标与铸造写口同窗联查：按意图取在手高旗，映出风险铸拦择一结果。
    flagByIntent() {
      const out = {};
      (this.flags || []).forEach(f => {
        if (f.status !== 'open' || !f.intent_id) return;
        if (f.level !== this.threshold) return;
        if (!out[f.intent_id]) out[f.intent_id] = f;
      });
      return out;
    },
    filtered() {
      if (!this.filter) return this.rows;
      const f = this.filter.toLowerCase();
      return this.rows.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
  },
  methods: {
    // 高旗在手即映红：正式区不可落笔，不得映成允许假绿。
    mintGate(r) {
      const flag = this.flagByIntent[r.intent_id];
      if (flag) {
        return { blocked: true, label: '风险铸拦 · 高旗禁止正式铸造', detail: flag.flag_code };
      }
      if (r.voucher_kind === 'shadow' && r.status === 'draft') {
        return { blocked: false, label: '影子草案 · 降旗后可升正', detail: 'shadow' };
      }
      if (r.voucher_kind === 'official' && r.status === 'active') {
        return { blocked: false, label: '正式凭证 · 已落正式区', detail: 'official' };
      }
      return { blocked: false, label: '—', detail: r.voucher_kind || '' };
    },
    async reload() {
      try {
        const [mints, risk] = await Promise.all([
          BridgeAPI.list_mints(),
          BridgeAPI.list_risk(),
        ]);
        this.rows = mints;
        this.flags = risk;
        this.error = '';
      } catch (e) {
        this.error = e.message;
      }
    },
  },
  mounted() {
    this.reload();
  },
  watch: {
    refreshKey() {
      this.reload();
    },
  },
  template: `
    <section class="panel bridge-panel">
      <header class="panel-head">
        <h2>铸造凭证</h2>
        <p class="hint">跨链桥铸赎守卫 · 铸造凭证视图</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫台说明 · 铸造凭证</summary>
        <p>正式铸造凭证须先封存见证；风险旗标拉高（阈值 high）后禁止正式铸造，正式区零增。高旗只许影子铸造草案（降旗后以新版本号升正），禁止先铸后补。</p>
        <p>旗标版本号与铸造写口同检不同表；高风险意图在铸造页按行映红，不得映成允许假绿。</p>
        <ul>
          <li>域：其它垂类行业 / web3 跨链桥资产铸赎</li>
          <li>风险铸拦阈值：{{ threshold }}（风控席一次定阈值）</li>
          <li>风险铸造互斥：双请求抢写，败阵留争用痕不记成功</li>
        </ul>
      </details>
      <p v-if="error" class="err">{{ error }}</p>

      <table class="data-table" v-if="filtered.length">
        <thead><tr><th>ID</th><th>凭证号</th><th>意图</th><th>风险铸拦</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id" :class="{ 'mint-blocked-row': mintGate(r).blocked }">
            <td>{{ r.id }}</td>
            <td class="mono">{{ r.voucher_code }}</td>
            <td>{{ r.intent_id }}</td>
            <td>
              <span :class="mintGate(r).blocked ? 'tag bad' : 'tag ok'">{{ mintGate(r).label }}</span>
              <span class="mono blocked" v-if="mintGate(r).blocked"> · {{ mintGate(r).detail }}</span>
            </td>
            <td class="mono">{{ JSON.stringify(r).slice(0,120) }}…</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无记录</p>
    </section>
  `,
};
