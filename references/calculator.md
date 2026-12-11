# 本地计算接口

Python 3.10+标准库，无安装依赖、联网、登录或外部提交。命令相对skill目录：

```bash
python3 scripts/calculate.py assets/examples.json
python3 scripts/calculate.py /绝对路径/本期输入.json > /绝对路径/本期计算.json
python3 scripts/calculate.py --include-input /绝对路径/本期输入.json > /绝对路径/本期计算-留档.json
```

支持单个请求或数组。整个数组验证成功才输出结果。失败返回 JSON 错误和退出码 2，提示已知字段或预期格式，省略原始输入、未知字段名、文件路径和底层异常内容。日期统一用 `YYYY-MM-DD`。金额为人民币元，推荐用最多两位小数的十进制字符串。1% 写成 `"0.01"`。必填数值确认没有时填 0。

## 公共字段

```json
{
  "id": "可选的底稿编号",
  "mode": "small_vat",
  "period_start": "2026-07-01",
  "period_end": "2026-09-30",
  "scope_confirmed": true,
  "data": {
    "cycle": "quarter",
    "sales": [{"net_sales": "250000.00", "rate": "0.01", "waive_exemption": false}],
    "prepaid": "0.00"
  }
}
```

`scope_confirmed=true` 表示操作者已经按以下适用条件完成业务范围和输入口径审核。它不代表在线政策核验或申报授权。代码的计算规则快照为2026-10-10，只接受2026—2027年内同一年度的所属期。

输出固定为草稿，包含可选底稿编号、公式、规则编号、政策索引和快照日期。请另记本次实际政策核验。`id` 可省略或使用 1 至 128 个可打印字符组成的脱敏编号，例如 `WP-001`，成功时会原样显示。默认省略原始 `data`。本地留档确有需要时，CLI 的 `--include-input` 或 Python 的 `calculate(req, include_input=True)` 会把完整的 `data` 加入成功输出的 `input` 字段。底稿编号和计算结果也可能涉及敏感信息。

金额按十进制四舍五入到分。应核对汇总结果与票面金额、所属期官方表及实际预填数据的差异。

## 模式与适用范围

### small_vat：普通按期小规模

`data` 必填：`cycle`（month/quarter）、`sales`数组、`prepaid`（同所属期合法已预缴）。每行 `net_sales` 为**不含税**销售额，`rate`为0.01或0.03，`waive_exemption`为是否放弃该交易免税。

仅已确认的小规模单位/个体普通境内交易；完整自然月/季，主体资格全期不变，全部收入（含未开票）已纳入。不得夹带不动产/土地、自然人按次、差额、旧货/固定资产特别优惠、其他免税或跨期红字项目。含税价须先按该笔实际征收率换算/按票面分离，再送入；免税交易收款与销售额口径按官方规则确认。

月起征点 10 万元，季起征点 30 万元，达到门槛按全部应税销售额计税。放弃起征点免税的交易仍计入门槛，且即使全期未达门槛，该笔也征税。实际按 3% 计税的交易须填 `waive_reduction: true`。未达门槛时，放弃减征开具 3% 专票还须同时填 `waive_exemption: true`。销项复算不扣采购成本。

2026 年所属期按通用旧表复算，合计应税销售额乘 3% 和适用减征的销售额乘 2% 分别舍入到分，再相减。结果的 `tax_before_separate_reduction` 是单独扣减前税额，`separate_reduction` 是单独填列的减征额。`rounding_adjustment_to_breakdown` 衔接分组复算与按合计销售额复算的舍入差额，计算结果满足「各组 `tax` 之和 + 此调整 = `tax_liability`」。旧表若需分别填列货物和服务等栏，或地方采用过渡表，应以对应栏次及实际预填值核对分币差异。

2027 年所属期按新版表使用适用的 1% 或 3% 逐征收率组复算并合计。1% 对应的减征已体现在计算税额中，`separate_reduction` 为 0。

### general_vat：普通一般计税

必填 `sales` 数组（每行 `net_sales`、`rate`，税率限0.13、0.09、0.06）、`deductible_input`（已审核可抵扣且尚未扣除另填的转出额）、`input_transfer_out`、`opening_credit`、`prepaid`。

按核定计税期间复算。默认 `cycle: "month"`，要求完整自然月。已确认适用季度计税的主体使用 `cycle: "quarter"`，要求完整自然季度。十日、十五日、短期间和其他不规则期间需专项处理。

仅支持普通境内一般计税，须先确认交易分类及抵扣资格。简易计税、免退税、差额和税额抵减等特殊项另算。不可抵扣发票从输入排除，已经排除的金额不能再转出一次。输出的留抵和预缴余额独立列示。

可在 `sales` 行提供 `confirmed_invoice_tax`，填已核实的该行票面税额，且这行 `net_sales` 也必须完全来自同一批发票。未开票销售单列并省略该字段。同一税率下，脚本只对已提供票税的行生成 `invoice_tax_reconciliation`：票面税额、这些发票金额按税率复算的税额，以及“票面减复算”的差额。`output_tax`、`tax_liability` 和 `due` 仍是按税率组计算的草稿金额。差额要用发票、总账和官方表复核。

### cit：普通居民企业所得税

必填 `assessment`（annual/prepayment）、`tax_base`、`employees_average`、`assets_average`、`industry_allowed`（非限制/禁止行业）、`prepaid`。

`tax_base` 是完成账税调整/优惠/亏损核验后的年度应纳税所得额，或本年累计预缴实际利润额，不能直接填未调整净利润。人数/资产输入对应期间规定平均数，人数可有小数；资产单位元。常规25%或符合小型微利5%判断，其他优惠/抵免、非居民、汇总纳税、个人独资/合伙不适用。

`annual` 要求完整年度。`prepayment` 从1月1日起累计，止日为所选月或季的最后一天。默认 `cycle: "month"`，按季预缴必须显式传 `cycle: "quarter"`。操作者须按该主体实际申报周期选填。`prepaid` 是此前累计实缴金额。年度多缴是退税候选，预缴多缴如何处理需按官方系统核验。短纳税年度另作底稿。

### payroll：居民工资累计预扣

必填：`income_ytd`、`exempt_income_ytd`、`basic_deduction_ytd`、`social_deductions_ytd`、`additional_deductions_ytd`、`other_deductions_ytd`、`relief_ytd`、`withheld_ytd`。

均为本单位本年度累计。起日填 1 月 1 日，止日为当前月末。`basic_deduction_method` 可选，默认 `standard`。只有核对相应资格后才能选择专项口径。

| `basic_deduction_method` | `basic_deduction_ytd` |
|---|---|
| `standard` | 5,000 元 × 本单位当年实际任职月数。可加整数 `employment_months_ytd` 核对实际月数。省略时仍检查 5,000 元倍数和所属月上限，实际月数仍由操作者核实。 |
| `first_wages_this_year` | 符合年度内首次取得工资薪金政策时，5,000 元 × 当年截至本月的日历月数。 |
| `prior_year_low_income` | 符合上年同一单位全年持续申报工资、收入不超过 6 万元且本年 1 月起仍在该单位取得工资等条件时，填 60,000 元。 |

原有的合规普通口径输入可以继续使用。此前已经按专项政策计算的输入应补填对应方法，即使金额恰好也满足普通口径的校验。其他扣除含依法核定捐赠等，前列已扣项目不得重复计入。`withheld_ytd` 只填截至上期的累计已扣税额。本期余额为负时暂不退税。非居民、劳务按次预扣及股权激励另算。

### iit_annual：居民综合所得汇算复算

完整年度；必填 `wages`（工资含选择并入的奖金）、`labor`（劳务）、`author_fees`（稿酬）、`royalties`（特许权）、`deductions`、`relief`、`withheld`。

前四项为已去除免税部分的相应全年收入（劳务等尚未作20%费用折算）；`deductions`仅6万元以外的合法专项/附加/其他扣除及准予扣除捐赠，不包含重复扣除。只涵盖境内居民普通综合所得，无境外抵免/特殊分项计税。年度最终税额减已缴得到差额；**正差额仍需审核12万元/400元等免办汇算条件和例外**，字段不叫最终应缴款。退税需官方受理，不代表已经退款。

### bonus_compare：单笔合格奖金方案比较

完整年度。必填 `annual_net_before_bonus`（奖金单独计税时，综合所得减6万元和该方案下合法扣除后的全年净额，**未截零**且可为负）、`bonus` 和 `eligible_once`。

并入计税的税基二选一：

- 提供 `merged_annual_net`，填本笔奖金已并入、并按这一方案重新核定扣除后的全年净额，未截零且可为负。公益捐赠等扣除限额随计税方法变化时，应分别核定税基。
- 已确认两种方案下扣除金额完全相同的，填 `deductions_unchanged: true`。此时使用 `annual_net_before_bonus + bonus`。

仅支持单笔符合条件的全年一次性奖金，须确认居民身份及年度内仍可使用单独计税。对单独计税的奖金本身另行扣除公益捐赠等款项、特殊减免、境外抵免或存在多笔奖金的情形，另行比较。结果只比较全年名义税额，汇算义务和本月扣款需另核。

### surcharges：普通境内附加

必填 `cycle`、`period_sales`（符合教育附加门槛定义的全期不含税销售额/营业额）、`city_base`、`education_base`、`local_education_base`、`city_rate`（0.07/0.05/0.01）、`six_taxes_eligible`。

完整月或季度。三项基数分别完成进口和境外、免抵、留抵退税等调整。跨地区分配、其他专项减免、期内六税两费资格变化需按实际申报口径另核，教育附加免征门槛仍按核定征期计算。教育附加门槛是**≤10 万/30 万元**，城建税不随该门槛免征。每项先将原税费额舍入到分，减去免征额，再将符合条件的六税两费减征额单独舍入到分并扣减。输出分别列示 `exemption_relief`（免征额）和 `six_taxes_reduction`（减征额）。

### stamp：两种常见印花税

必填 `item`（goods_contract / capital_books）、`taxable_amount`、`six_taxes_eligible`。

动产买卖合同仅普通应税企业合同，书立人包括自然人或个体工商户的动产合同不适用。计税金额只扣单列的增值税。资金账簿仅填实收资本或股本与资本公积的尚未缴税增加额。其他合同、产权、证券交易或其他专项免税另算。草稿按减半后的税额舍入到分，再倒算减免额。按所属期核对正式表的减免额和分币差异。

单条请求只汇总同一税目、同一减免资格的税源。申报期内优惠资格变化时，先按各税源的纳税义务发生日期归入适用期间，再用数组分行复算。以下二季度两份合同分别于 4 月、5 月书立。企业 5 月起登记一般纳税人且无其他适用减半的资格。两行各得 150 元、300 元，合计 450 元。

```json
[
  {"mode":"stamp","period_start":"2026-04-01","period_end":"2026-04-30","scope_confirmed":true,"data":{"item":"goods_contract","taxable_amount":"1000000","six_taxes_eligible":true}},
  {"mode":"stamp","period_start":"2026-05-01","period_end":"2026-06-30","scope_confirmed":true,"data":{"item":"goods_contract","taxable_amount":"1000000","six_taxes_eligible":false}}
]
```

分行日期用于底稿核对优惠资格。正式申报按主管税务机关核定的周期及实际税源日期填报。

## 输入之外必须保留

公司和资料来源、政策本次核验、税种认定/资格证据、调整明细、申报表版本和差额说明。JSON计算成功只能证明输入满足已实现算法，不能证明原始账务完整、政策适用或已申报。
