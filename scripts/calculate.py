#!/usr/bin/env python3
"""有限范围中国计税复算；无网络/申报接口。金额为人民币元。"""
import argparse
import calendar
import json
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

D = Decimal
ZERO = D('0')
CENT = D('0.01')
SNAPSHOT = '2026-10-10'
ANNUAL = [(36000, '.03', 0), (144000, '.10', 2520),
          (300000, '.20', 16920), (420000, '.25', 31920),
          (660000, '.30', 52920), (960000, '.35', 85920),
          (None, '.45', 181920)]


class InputError(ValueError):
    """Controlled validation message safe to show in CLI output."""


def check(condition, message):
    if not condition:
        raise InputError(message)


def fields(obj, required, optional=()):
    check(isinstance(obj, dict), '输入必须是对象')
    required = set(required.split())
    missing = required - obj.keys()
    check(not missing, '缺字段: ' + ', '.join(sorted(missing)))
    check(obj.keys() <= required | set(optional),
          '存在未知字段，请核对该模式的输入格式')


def number(obj, key):
    value = obj[key]
    check(isinstance(value, (str, int, D)) and not isinstance(value, bool),
          key + ' 请使用十进制字符串或整数')
    try:
        result = D(value)
    except (InvalidOperation, TypeError, ValueError):
        raise InputError(key + ' 必须是有效的十进制数字') from None
    check(result.is_finite(), key + ' 必须是有限数字')
    check(result.copy_abs() < D('1e18'), key + ' 超过本工具数值范围')
    return result


def money(obj, key, *, signed=False):
    result = number(obj, key)
    check(signed or result >= 0, key + ' 金额不得为负，红字和更正需专项处理')
    check(result == result.quantize(CENT), key + ' 金额最多两位小数，单位为元')
    return result


def flag(obj, key):
    check(type(obj[key]) is bool, key + ' 必须是布尔值')
    return obj[key]


def q(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def request_date(req, key):
    value = req[key]
    message = key + ' 必须为有效日期，格式 YYYY-MM-DD'
    check(isinstance(value, str), message)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise InputError(message) from None
    check(value == parsed.isoformat(), message)
    return parsed


def tax(base, monthly=False):
    base = max(base, ZERO)
    divisor = D(12) if monthly else D(1)
    for ceiling, rate, deduction in ANNUAL:
        if ceiling is None or base <= D(ceiling) / divisor:
            return {'base': base, 'rate': D(rate),
                    'quick_deduction': D(deduction) / divisor,
                    'tax': q(base * D(rate) - D(deduction) / divisor)}


def validate_natural_period(req, cycle):
    check(cycle in ('month', 'quarter'), 'cycle 必须为 month 或 quarter')
    start, end = date.fromisoformat(req['period_start']), date.fromisoformat(req['period_end'])
    first_month = end.month if cycle == 'month' else ((end.month - 1) // 3) * 3 + 1
    last_month = first_month if cycle == 'month' else first_month + 2
    check(start == date(end.year, first_month, 1) and
          end == date(end.year, last_month, calendar.monthrange(end.year, last_month)[1]),
          '本模式要求完整自然月或季度。短期间或不规则期间需专项核验')


def annual_period(req):
    year = date.fromisoformat(req['period_end']).year
    check(req['period_start'] == f'{year}-01-01' and req['period_end'] == f'{year}-12-31',
          '本模式要求完整年度；短纳税年度需专项核验')


def small_vat(req, data):
    fields(data, 'cycle sales prepaid')
    cycle = data['cycle']
    validate_natural_period(req, cycle)
    threshold = D(100000 if cycle == 'month' else 300000)
    check(isinstance(data['sales'], list) and data['sales'], 'sales 需至少一行；零收入填明确的0行')
    rows = []
    for row in data['sales']:
        fields(row, 'net_sales rate waive_exemption', ('waive_reduction',))
        net, rate = money(row, 'net_sales'), number(row, 'rate')
        check(rate in (D('.01'), D('.03')), '仅普通1%/3%小规模业务')
        waive_reduction = 'waive_reduction' in row and flag(row, 'waive_reduction')
        check(not waive_reduction or rate == D('.03'), '放弃减征的销售行应使用3%征收率')
        rows.append((net, rate, flag(row, 'waive_exemption'), waive_reduction))
    total = sum((r[0] for r in rows), ZERO)
    below = total < threshold  # 2026增值税法第23条，等于起征点也全额计税。
    reduced_rate, statutory_rate = D('.01'), D('.03')
    taxable_by_rate = {reduced_rate: ZERO, statutory_rate: ZERO}
    for net, rate, waive_exemption, waive_reduction in rows:
        check(not (below and waive_reduction and not waive_exemption),
              '未达起征点时，放弃减征开具3%专票须同时确认 waive_exemption=true')
        if below and not waive_exemption:
            continue
        if net > ZERO and rate == statutory_rate:
            check(waive_reduction, '按3%计税须另行确认放弃减征（waive_reduction=true）')
        taxable_by_rate[rate] += net

    # 2026 通用旧表将3%法定应纳额和降至1%的减征额分别列报。
    # 2027 新表按适用的规定征收率填报，1%税额不再通过主表减征栏抵减。
    use_2026_form = req['period_end'].startswith('2026-')
    taxable_sales = sum(taxable_by_rate.values(), ZERO)
    breakdown = []
    for rate, net in taxable_by_rate.items():
        before_reduction = q(net * (statutory_rate if use_2026_form else rate))
        reduction = q(net * (statutory_rate - rate)) if use_2026_form else ZERO
        breakdown.append({'rate': rate, 'taxable_sales': net,
                          'tax_before_separate_reduction': before_reduction,
                          'separate_reduction': reduction, 'tax': before_reduction - reduction})

    breakdown_gross = sum((row['tax_before_separate_reduction'] for row in breakdown), ZERO)
    gross_tax = q(taxable_sales * statutory_rate) if use_2026_form else breakdown_gross
    reduction = sum((row['separate_reduction'] for row in breakdown), ZERO)
    liability = gross_tax - reduction
    prepaid = money(data, 'prepaid')
    return {'sales_total': total, 'threshold': threshold, 'below_threshold': below,
            'exempt_sales': total - taxable_sales, 'breakdown': breakdown,
            'tax_before_separate_reduction': gross_tax, 'separate_reduction': reduction,
            'rounding_adjustment_to_breakdown': gross_tax - breakdown_gross,
            'tax_liability': liability,
            'prepaid': prepaid, 'due': max(liability - prepaid, ZERO),
            'prepayment_balance_to_review': max(prepaid - liability, ZERO),
            'formula': ('应税销售额合计×3%−适用1%的应税销售额×2%，应纳额和减征额各舍入到分后相减，再减已预缴'
                        if use_2026_form else '各征收率组应税不含税销售额×实际征收率，按组舍入后合计，再减已预缴'),
            'policy_ids': ['VAT-LAW', 'VAT-2026-10', 'VAT-2026-4',
                           'VAT-FORM-2026' if use_2026_form else 'VAT-FORM-2027']}


def general_vat(req, data):
    fields(data, 'sales deductible_input input_transfer_out opening_credit prepaid', ('cycle',))
    cycle = data.get('cycle', 'month')
    validate_natural_period(req, cycle)
    check(isinstance(data['sales'], list) and data['sales'], 'sales 需至少一行')
    groups = {r: ZERO for r in (D('.13'), D('.09'), D('.06'))}
    invoice_groups = {}
    for row in data['sales']:
        fields(row, 'net_sales rate', ('confirmed_invoice_tax',))
        rate = number(row, 'rate')
        check(rate in groups, '一般模式仅普通13%/9%/6%；简易/免税/出口等另算')
        net_sales = money(row, 'net_sales')
        groups[rate] += net_sales
        if 'confirmed_invoice_tax' in row:
            invoice_sales, invoice_tax = invoice_groups.get(rate, (ZERO, ZERO))
            invoice_groups[rate] = (invoice_sales + net_sales,
                                    invoice_tax + money(row, 'confirmed_invoice_tax'))
    breakdown = [{'rate': r, 'net_sales': n, 'output_tax': q(n * r)} for r, n in groups.items()]
    output = sum((r['output_tax'] for r in breakdown), ZERO)
    inputs = money(data, 'deductible_input')
    transfer = money(data, 'input_transfer_out')
    opening, prepaid = money(data, 'opening_credit'), money(data, 'prepaid')
    balance = output + transfer - inputs - opening
    liability = max(balance, ZERO)
    result = {'cycle': cycle, 'breakdown': breakdown, 'output_tax': output, 'input_credit': inputs,
              'input_transfer_out': transfer, 'opening_credit': opening,
              'tax_liability': liability, 'carryforward_input_credit': max(-balance, ZERO),
              'prepaid': prepaid, 'due': max(liability - prepaid, ZERO),
              'prepayment_balance_to_review': max(prepaid - liability, ZERO),
              'formula': '按税率组销售额复算销项+进项转出−本期可抵扣进项−上期留抵；预缴另外扣减',
              'policy_ids': ['VAT-LAW', 'VAT-REG']}
    if invoice_groups:
        reconciliation = []
        for rate, (invoice_sales, invoice_tax) in invoice_groups.items():
            recalculated_tax = q(invoice_sales * rate)
            reconciliation.append({'rate': rate, 'confirmed_invoice_net_sales': invoice_sales,
                                   'confirmed_invoice_tax': invoice_tax,
                                   'recalculated_invoice_tax': recalculated_tax,
                                   'difference_confirmed_minus_recalculated': invoice_tax - recalculated_tax})
        result['invoice_tax_reconciliation'] = reconciliation
    return result


def cit(req, data):
    fields(data, 'assessment tax_base employees_average assets_average industry_allowed prepaid', ('cycle',))
    check(data['assessment'] in ('annual', 'prepayment'), 'assessment 必须为 annual/prepayment')
    if data['assessment'] == 'annual':
        check('cycle' not in data, '年度汇算无需 cycle')
        annual_period(req)
    else:
        cycle = data.get('cycle', 'month')
        check(cycle in ('month', 'quarter'), '预缴 cycle 必须为 month 或 quarter')
        end = date.fromisoformat(req['period_end'])
        check(req['period_start'] == f'{end.year}-01-01', '预缴基数及已预缴必须为本年累计')
        check(end.day == calendar.monthrange(end.year, end.month)[1] and
              (cycle == 'month' or end.month in (3, 6, 9, 12)),
              '累计预缴止日须为所选月或季的最后一天')
    base = max(money(data, 'tax_base', signed=True), ZERO)
    employees = number(data, 'employees_average')
    check(employees >= 0, '从业人数不能为负')
    assets = money(data, 'assets_average')
    small = flag(data, 'industry_allowed') and base <= 3000000 and employees <= 300 and assets <= 50000000
    rate = D('.05') if small else D('.25')
    liability, prepaid = q(base * rate), money(data, 'prepaid')
    return {'assessment': data['assessment'], 'tax_base': base,
            'small_low_profit_eligible_on_inputs': small, 'effective_rate': rate,
            'tax_liability': liability, 'prepaid': prepaid,
            'due': max(liability - prepaid, ZERO),
            'overpayment_to_review': max(prepaid - liability, ZERO),
            'formula': '已审核年度应纳税所得额/累计实际利润额×有效税率−累计已预缴',
            'policy_ids': ['CIT-LAW', 'SME-2023-12']}


def payroll(req, data):
    amount_fields = ('income_ytd exempt_income_ytd basic_deduction_ytd social_deductions_ytd '
                     'additional_deductions_ytd other_deductions_ytd relief_ytd withheld_ytd')
    fields(data, amount_fields, ('basic_deduction_method', 'employment_months_ytd'))
    end = date.fromisoformat(req['period_end'])
    check(req['period_start'] == f'{end.year}-01-01' and end.day == calendar.monthrange(end.year, end.month)[1],
          '工资数据必须为当年截至本月末在本单位的累计数据')
    values = {key: money(data, key) for key in amount_fields.split()}
    basic = values['basic_deduction_ytd']
    method = data.get('basic_deduction_method', 'standard')
    policy_ids = ['IIT-LAW', 'IIT-WITHHOLD']
    if 'employment_months_ytd' in data:
        months = data['employment_months_ytd']
        check(type(months) is int and 0 <= months <= end.month,
              'employment_months_ytd 必须为不超过本年截至本月月份数的非负整数')
        check(method == 'standard', 'employment_months_ytd 仅用于 standard 口径')
        check(basic == 5000 * months, 'basic_deduction_ytd 必须等于5000元乘以本单位实际任职月数')
    if method == 'standard':
        check(basic % 5000 == 0 and basic <= 5000 * end.month,
              '普通口径 basic_deduction_ytd 须为5000元的整数倍且不超过当年截至本月的上限')
    elif method == 'first_wages_this_year':
        check(basic == 5000 * end.month,
              '年度首次取得工资的 basic_deduction_ytd 须为5000元乘以本年截至本月的月份数')
        policy_ids.append('IIT-WITHHOLD-FIRST-WAGES')
    elif method == 'prior_year_low_income':
        check(basic == 60000, '符合简便预扣条件时 basic_deduction_ytd 须为60000元')
        policy_ids.append('IIT-WITHHOLD-LOW-INCOME')
    else:
        raise InputError('basic_deduction_method 仅接受 standard、first_wages_this_year、prior_year_low_income')
    check(values['exempt_income_ytd'] <= values['income_ytd'], '免税收入不能超过累计收入')
    deductions = sum((values[k] for k in ('exempt_income_ytd', 'basic_deduction_ytd',
                     'social_deductions_ytd', 'additional_deductions_ytd', 'other_deductions_ytd')), ZERO)
    result = tax(values['income_ytd'] - deductions)
    after_relief = max(result['tax'] - values['relief_ytd'], ZERO)
    result.update({'basic_deduction_method': method, 'basic_deduction_ytd': basic,
                   'tax_after_relief': after_relief, 'withheld_ytd': values['withheld_ytd'],
                   'due': max(after_relief - values['withheld_ytd'], ZERO),
                   'excess_withheld_no_current_refund': max(values['withheld_ytd'] - after_relief, ZERO),
                   'formula': '累计收入−累计免税/费用/扣除→年度级距税额−累计减免−累计已扣；负数当期不退',
                   'policy_ids': policy_ids})
    return result


def iit_annual(req, data):
    fields(data, 'wages labor author_fees royalties deductions relief withheld')
    annual_period(req)
    values = {key: money(data, key) for key in data}
    income = values['wages'] + values['labor'] * D('.8') + values['author_fees'] * D('.56') + values['royalties'] * D('.8')
    net = income - D(60000) - values['deductions']
    result = tax(net)
    liability = max(result['tax'] - values['relief'], ZERO)
    result.update({'income_amount': income, 'net_before_floor': net,
                   'tax_after_relief': liability, 'withheld': values['withheld'],
                   'balance_payable_before_filing_exemption_review': max(liability - values['withheld'], ZERO),
                   'refund_candidate': max(values['withheld'] - liability, ZERO),
                   'filing_exemption_review_required': True,
                   'formula': '工资+劳务×80%+稿酬×56%+特许权×80%−60000−合法扣除→年度税额−减免−已缴',
                   'policy_ids': ['IIT-LAW', 'IIT-FILING-2023-32']})
    return result


def bonus_compare(req, data):
    fields(data, 'annual_net_before_bonus bonus eligible_once', ('merged_annual_net', 'deductions_unchanged'))
    annual_period(req)
    check(flag(data, 'eligible_once'), '需符合全年一次性奖金条件且本年单独计税机会尚可用')
    net = money(data, 'annual_net_before_bonus', signed=True)
    bonus = money(data, 'bonus')
    check(('merged_annual_net' in data) != ('deductions_unchanged' in data),
          '须二选一：提供重新核定的 merged_annual_net，或确认 deductions_unchanged=true')
    if 'merged_annual_net' in data:
        merged_net = money(data, 'merged_annual_net', signed=True)
    else:
        check(flag(data, 'deductions_unchanged'), '扣除不同时须提供重新核定的 merged_annual_net')
        merged_net = net + bonus
    monthly = tax(bonus / D(12), monthly=True)
    bonus_tax = q(bonus * monthly['rate'] - monthly['quick_deduction'])
    separate = tax(net)['tax'] + bonus_tax
    merged = tax(merged_net)['tax']
    return {'annual_net_before_bonus': net, 'bonus': bonus, 'merged_annual_net': merged_net,
            'bonus_monthly_basis': bonus / D(12), 'bonus_rate': monthly['rate'],
            'bonus_quick_deduction': monthly['quick_deduction'], 'bonus_separate_tax': bonus_tax,
            'separate_total_annual_tax': separate, 'merged_total_annual_tax': merged,
            'lower_tax_option': 'equal' if merged == separate else ('merged' if merged < separate else 'separate'),
            'difference': abs(merged - separate),
            'formula': '比较单独方案综合所得税+奖金单独税，与按并入方案净所得计算的综合所得税',
            'policy_ids': ['IIT-LAW', 'IIT-BONUS', 'IIT-BONUS-ONCE']}


def surcharges(req, data):
    fields(data, 'cycle period_sales city_base education_base local_education_base city_rate six_taxes_eligible')
    cycle = data['cycle']
    validate_natural_period(req, cycle)
    threshold = D(100000 if cycle == 'month' else 300000)
    sales = money(data, 'period_sales')
    city_rate = number(data, 'city_rate')
    check(city_rate in (D('.07'), D('.05'), D('.01')), '城建税率必须已按所在地确认7%/5%/1%')
    reduction_rate = D('.5') if flag(data, 'six_taxes_eligible') else ZERO
    exempt = sales <= threshold  # 财税2016年第12号“不超过”，与增值税不同。
    rows = []
    for label, field, rate in [('city_tax', 'city_base', city_rate),
                               ('education', 'education_base', D('.03')),
                               ('local_education', 'local_education_base', D('.02'))]:
        base = money(data, field)
        gross = q(base * rate)
        exemption_relief = gross if exempt and label != 'city_tax' else ZERO
        six_taxes_reduction = q((gross - exemption_relief) * reduction_rate)
        relief = exemption_relief + six_taxes_reduction
        rows.append({'item': label, 'base': base, 'rate': rate, 'gross_tax': gross,
                     'exemption_relief': exemption_relief, 'six_taxes_reduction': six_taxes_reduction,
                     'relief': relief, 'tax': gross - relief})
    return {'education_exempt': exempt, 'six_taxes_half': reduction_rate > ZERO,
            'breakdown': rows, 'tax_liability': sum((r['tax'] for r in rows), ZERO),
            'formula': '应纳税费额和减征额分别舍入到分，先扣教育附加免征，再扣六税两费减征额',
            'policy_ids': ['SURCHARGE-LAW', 'EDU-RATES', 'EDU-2016-12', 'SME-2023-12', 'SURCHARGE-FORM']}


def stamp(req, data):
    fields(data, 'item taxable_amount six_taxes_eligible')
    rates = {'goods_contract': D('.0003'), 'capital_books': D('.00025')}
    item = data['item']
    check(isinstance(item, str) and item in rates, '仅动产买卖合同/资金账簿，其他税目另核验')
    base, rate = money(data, 'taxable_amount'), rates[item]
    gross = q(base * rate)
    payable = q(base * rate * D('.5')) if flag(data, 'six_taxes_eligible') else gross
    reduction = gross - payable
    return {'taxable_amount': base, 'rate': rate, 'gross_tax': gross,
            'reduction': reduction, 'tax_liability': gross - reduction,
            'formula': '已核实计税金额×税率，符合六税两费减半条件时按减半后的税额舍入',
            'policy_ids': ['STAMP-LAW', 'STAMP-GOODS' if item == 'goods_contract' else 'STAMP-CAPITAL',
                           'SME-2023-12', 'SIX-TAX-FAQ', 'STAMP-FORM']}


MODES = {'small_vat': small_vat, 'general_vat': general_vat, 'cit': cit,
         'payroll': payroll, 'iit_annual': iit_annual, 'bonus_compare': bonus_compare,
         'surcharges': surcharges, 'stamp': stamp}


def calculate(req, *, include_input=False):
    fields(req, 'mode period_start period_end scope_confirmed data', ('id',))
    check(flag(req, 'scope_confirmed'), '需先按calculator.md确认主体/资格、数据口径与业务范围')
    start, end = request_date(req, 'period_start'), request_date(req, 'period_end')
    check(date(2026, 1, 1) <= start <= end <= date(2027, 12, 31) and start.year == end.year,
          '仅支持2026—2027同一年度内所属期；旧期/跨年/优惠到期需更新政策与算法')
    mode = req['mode']
    check(isinstance(mode, str) and mode in MODES, 'mode 必须为计算接口列出的模式名称')
    workpaper_id = req.get('id')
    check(workpaper_id is None or (isinstance(workpaper_id, str) and
          0 < len(workpaper_id) <= 128 and workpaper_id.isprintable() and workpaper_id.strip()),
          'id 须为1至128个可见字符组成的脱敏编号，或省略')
    result = MODES[mode](req, req['data'])
    calculation = {'id': workpaper_id, 'mode': mode, 'period_start': req['period_start'],
                   'period_end': req['period_end'], 'status': 'draft_calculation_not_filed',
                   'currency': 'CNY', 'policy_snapshot': SNAPSHOT,
                   'policy_index': 'references/policies.md', 'current_policy_review_required': True,
                   'rounding': 'Decimal ROUND_HALF_UP; cents; reconcile official form rounding',
                   'result': result}
    if include_input is True:
        calculation['input'] = req['data']
    return calculation


def encode(obj):
    if isinstance(obj, D):
        return format(obj, 'f')
    raise TypeError(type(obj).__name__)


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError('命令用法错误，请运行 calculate.py --help 核对参数')


def main():
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument('input', help='JSON文件，单个请求或请求数组；- 从stdin读取')
    parser.add_argument('--include-input', action='store_true', help='本地留档需要时在输出中附带原始 data')
    try:
        args = parser.parse_args()
        raw = sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8')
        payload = json.loads(raw, parse_float=D)
        check(not isinstance(payload, list) or bool(payload), '请求数组不能为空')
        if isinstance(payload, list):
            result = [calculate(req, include_input=args.include_input) for req in payload]
        else:
            result = calculate(payload, include_input=args.include_input)
        output = json.dumps({'success': True, 'calculations': result}, ensure_ascii=False, indent=2, default=encode)
    except InputError as exc:
        error = str(exc)
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        error = '输入必须为有效的 UTF-8 JSON，且嵌套深度不能超出解析范围'
    except OSError:
        error = '无法读取输入，请核对输入文件和读取权限'
    except (ValueError, TypeError, KeyError, InvalidOperation):
        error = '无法解析或计算输入，请核对计算接口的字段及类型'
    else:
        print(output)
        return 0
    print(json.dumps({'success': False, 'error': error}, ensure_ascii=False))
    return 2


if __name__ == '__main__':
    sys.exit(main())
