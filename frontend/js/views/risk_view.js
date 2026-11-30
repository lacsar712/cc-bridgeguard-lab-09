const BGRiskView = {
  props: ["refreshKey"],
  data() {
    return {
      flags: [],
      mints: [],
      error: '',
      filter: '',
      threshold: 'high',
    };
  },
  computed: {
    // 铸写口对照：正式区已落笔凭证（影口径不计入）。
    officialByIntent() {
      const out = {};
      (this.mints || []).forEach(m => {
        if (m.voucher_kind === 'official' && m.status === 'active') {
          out[m.intent_id] = (out[m.intent_id] || 0) + 1;
        }
      });
      return out;
    },
    // 逐行映证：旗标阈值 vs 铸写口同窗对照，供沿革对账。
    rows() {
      return (this.flags || []).map(f => {
        const high = f.level === this.threshold && f.status === 'open';
        const official = f.intent_id ? (this.officialByIntent[f.intent_id] || 0) : 0;
        let gate;
        if (high && official > 0) {
          gate = '撞线：高旗在手仍落了正式铸造';
        } else if (high) {
          gate = '铸写口已拦：正式区零增';
        } else {
          gate = '低于阈值，不拦正式铸造';
        }
        return { ...f, high, official, gate };
      });
    },
    filtered() {
      if (!this.filter) return this.rows;
      const f = this.filter.toLowerCase();
      return this.rows.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
  },
  methods: {
    async reload() {
      try {
        const [flags, mints] = await Promise.all([
          BridgeAPI.list_risk(),
          BridgeAPI.list_mints(),
        ]);
        this.flags = flags;
        this.mints = mints;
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
        <h2>风险旗标</h2>
        <p class="hint">跨链桥铸赎守卫 · 风险旗标视图</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫台说明 · 风险旗标</summary>
        <p>风控席一次定铸造阈值（当前阈值：<b>{{ threshold }}</b>）。风险旗标拉高后禁止正式铸造；旗标阈值与铸写口同窗联检，禁先铸后降旗。</p>
        <p>高旗意图只许影子铸造草案，降旗后以新版本号覆盖写入升正；禁止把风险页改色糊弄铸写口。</p>
        <ul>
          <li>域：其它垂类行业 / web3 跨链桥资产铸赎</li>
          <li>旗标阈值与铸写口同检不同表</li>
          <li>空桩：终局性预言机桥、合规筛查桥返回 501</li>
        </ul>
      </details>
      <p v-if="error" class="err">{{ error }}</p>

      <table class="data-table" v-if="filtered.length">
        <thead><tr><th>ID</th><th>旗标</th><th>意图</th><th>阈值</th><th>铸写口对照</th><th>映证</th></tr></thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id" :class="{ 'flag-hit-row': r.high && r.official > 0 }">
            <td>{{ r.id }}</td>
            <td class="mono">{{ r.flag_code }}</td>
            <td>{{ r.intent_id || '全局' }}</td>
            <td>{{ r.level }}</td>
            <td class="mono">formal={{ r.official }}</td>
            <td>
              <span :class="r.high ? 'tag bad' : 'tag ok'">{{ r.gate }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无记录</p>
    </section>
  `,
};
