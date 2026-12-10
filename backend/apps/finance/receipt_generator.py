import io
import os
import uuid
from decimal import Decimal
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont


SLIP_RED = (180, 31, 36)
VALUE_INK = (17, 24, 39)
MUTED_INK = (100, 116, 139)
STAMP_GREEN = (15, 118, 110)
STAMP_BG = (240, 253, 250)


def _load_font(size, bold=False):
    candidates = []
    if bold:
        candidates.extend([
            "C:/Windows/Fonts/segoeui_b.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ])
    else:
        candidates.extend([
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ])
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _integer_to_words(n: int) -> str:
    ones = [
        '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
        'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
        'Seventeen', 'Eighteen', 'Nineteen',
    ]
    tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']
    if n <= 0:
        return 'Zero'

    def below_thousand(num: int) -> str:
        parts = []
        if num >= 100:
            parts.append(f"{ones[num // 100]} Hundred")
            num %= 100
        if num >= 20:
            t_word = tens[num // 10]
            o_word = ones[num % 10]
            parts.append(f"{t_word}-{o_word}" if o_word else t_word)
        elif num > 0:
            parts.append(ones[num])
        return ' '.join(parts)

    scales = [(1_000_000_000, 'Billion'), (1_000_000, 'Million'), (1_000, 'Thousand'), (1, '')]
    rem = n
    chunks = []
    for val, label in scales:
        if rem >= val:
            chunk = rem // val
            rem %= val
            w = below_thousand(chunk)
            chunks.append(f"{w} {label}".strip() if label else w)
    return ' '.join(chunks).strip()


def number_to_kwd_words(amount: Decimal) -> str:
    safe_amt = max(Decimal('0.000'), Decimal(str(amount)))
    total_fils = int((safe_amt * 1000).quantize(Decimal('1')))
    dinars = total_fils // 1000
    fils = total_fils % 1000
    if dinars == 0 and fils == 0:
        return 'Zero Kuwaiti Dinars Only'
    dinar_label = 'Kuwaiti Dinar' if dinars == 1 else 'Kuwaiti Dinars'
    if dinars > 0 and fils > 0:
        return f"{_integer_to_words(dinars)} {dinar_label} and {_integer_to_words(fils)} Fils Only"
    if dinars > 0:
        return f"{_integer_to_words(dinars)} {dinar_label} Only"
    return f"{_integer_to_words(fils)} Fils Only"


def _truncate(text: str, max_len: int) -> str:
    cleaned = ' '.join(str(text or '').split())
    if len(cleaned) <= max_len:
        return cleaned
    return f"{cleaned[:max(0, max_len - 3)].strip()}..."


def _find_logo_path():
    base_dir = str(settings.BASE_DIR)
    root_dir = os.path.dirname(base_dir)
    candidates = [
        os.path.join(root_dir, 'frontend', 'public', 'document_logo.png'),
        os.path.join(base_dir, 'static', 'document_logo.png'),
        os.path.join(root_dir, 'frontend', 'dist', 'document_logo.png'),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def _paste_fitted_image(canvas: Image.Image, img_field, box, keep_alpha=True):
    """
    Pastes an ImageField centered & fitted inside (x1, y1, x2, y2).
    """
    if not img_field:
        return False
    try:
        path = img_field.path
        if not path or not os.path.exists(path):
            return False
        with Image.open(path) as src:
            img = src.convert('RGBA' if keep_alpha else 'RGB')
            x1, y1, x2, y2 = box
            max_w = max(1, x2 - x1)
            max_h = max(1, y2 - y1)
            img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            px = x1 + (max_w - img.width) // 2
            py = y1 + (max_h - img.height) // 2
            if keep_alpha:
                canvas.paste(img, (px, py), img)
            else:
                canvas.paste(img, (px, py))
            return True
    except Exception:
        return False


def _draw_dotted_line(draw: ImageDraw.ImageDraw, x1: int, y: int, x2: int, color=SLIP_RED):
    x = x1
    while x < x2:
        draw.line([(x, y), (min(x + 4, x2), y)], fill=color, width=2)
        x += 8


def generate_signed_payment_receipt_image(
    bundle,
    worker,
    cash_officer,
    cash_office=None,
    otp_record=None,
    remarks=None,
    recipient_name=None,
    collector=None,
):
    """
    Renders a crisp 1/2 A4-proportioned PNG Payment Slip receipt embedding both
    the receiving technician's and cash officer's server-stored signatures and OTP verification metadata.
    Returns (filename, ContentFile).
    """
    receiving_user = collector or worker
    is_alternate_collector = bool(
        collector is not None and worker is not None and getattr(collector, 'pk', None) != getattr(worker, 'pk', None)
    )
    width, height = 1588, 1118
    canvas = Image.new('RGB', (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    f_title_lg = _load_font(34, bold=True)
    f_title_md = _load_font(25, bold=True)
    f_label = _load_font(22, bold=True)
    f_value = _load_font(23, bold=True)
    f_small = _load_font(18, bold=False)
    f_small_b = _load_font(18, bold=True)
    f_amount = _load_font(30, bold=True)
    f_serial = _load_font(34, bold=True)

    pad_x = 52
    top_y = 36

    # 1. Header Box
    header_h = 200
    draw.rounded_rectangle(
        [pad_x, top_y, width - pad_x, top_y + header_h],
        radius=18,
        outline=SLIP_RED,
        width=3,
        fill=(255, 255, 255),
    )

    # Left: Corporate Info
    corp_x = pad_x + 28
    draw.text((corp_x, top_y + 20), "Grand Hyper", fill=SLIP_RED, font=f_title_lg)
    draw.text((corp_x, top_y + 66), "Corporate Office • Cash Settlement Receipt", fill=SLIP_RED, font=f_small)
    draw.text((corp_x, top_y + 92), "4th Floor - Al Buraq Mall, IBN Khaldoun St.", fill=SLIP_RED, font=f_small)
    draw.text((corp_x, top_y + 118), "Hawally, Kuwait  |  Tel.: +965 22671551/2/3", fill=SLIP_RED, font=f_small)
    if cash_office:
        co_label = f"Cash Office: {cash_office.store_id} - {cash_office.store_name}"
        draw.text((corp_x, top_y + 150), _truncate(co_label, 52), fill=VALUE_INK, font=f_small_b)

    # Center: Logo + Title
    logo_path = _find_logo_path()
    center_x = width // 2
    if logo_path:
        try:
            with Image.open(logo_path) as logo:
                lg = logo.convert('RGBA')
                lg.thumbnail((220, 96), Image.Resampling.LANCZOS)
                canvas.paste(lg, (center_x - lg.width // 2, top_y + 16), lg)
        except Exception:
            pass
    title_text = "PAYMENT SLIP"
    tw = draw.textlength(title_text, font=f_title_md)
    draw.text((center_x - tw / 2, top_y + 124), title_text, fill=SLIP_RED, font=f_title_md)
    sub_badge = "DIGITALLY SIGNED & OTP VERIFIED"
    sw = draw.textlength(sub_badge, font=f_small_b)
    draw.text((center_x - sw / 2, top_y + 160), sub_badge, fill=STAMP_GREEN, font=f_small_b)

    # Right: Receiving Technician Photo
    photo_box = (width - pad_x - 180, top_y + 20, width - pad_x - 24, top_y + 176)
    draw.rounded_rectangle(photo_box, radius=10, outline=SLIP_RED, width=2, fill=(248, 250, 252))
    pasted_photo = _paste_fitted_image(
        canvas, getattr(receiving_user, 'profile_image', None),
        (photo_box[0] + 4, photo_box[1] + 4, photo_box[2] - 4, photo_box[3] - 4),
        keep_alpha=False,
    )
    if not pasted_photo:
        no_ph = "NO PHOTO"
        nw = draw.textlength(no_ph, font=f_small)
        draw.text(
            ((photo_box[0] + photo_box[2]) / 2 - nw / 2, (photo_box[1] + photo_box[3]) / 2 - 10),
            no_ph, fill=MUTED_INK, font=f_small,
        )

    # 2. Middle Meta + Amount Box
    mid_y = top_y + header_h + 26
    left_w = 960
    amount_x = width - pad_x - 420

    now_local = timezone.localtime(timezone.now())
    date_str = now_local.strftime('%d-%m-%Y %H:%M')

    expenses = list(bundle.expenses.select_related(
        'ticket__nature__sub_department__department',
        'ticket__store',
        'expense_type',
    ).all())
    depts, subdepts, cats = set(), set(), set()
    for exp in expenses:
        if exp.ticket:
            if exp.ticket.department:
                depts.add(exp.ticket.department.department_name)
            if exp.ticket.nature and exp.ticket.nature.sub_department:
                subdepts.add(exp.ticket.nature.sub_department.sub_department_name)
        if exp.expense_type:
            cats.add(exp.expense_type.expense_name)

    is_credit_bundle = bool(getattr(bundle, 'is_credit_bundle', False))
    divisions = ', '.join(sorted(depts | subdepts)) or 'Maintenance Division'
    ledger = bundle.ledgers.select_related('ledger_group').first()
    group_name = ledger.ledger_group.group_name if (ledger and ledger.ledger_group) else ''
    head_parts = ['Credit Bill Settlement (Main CO)' if is_credit_bundle else 'Maintenance Expenses']
    if cats:
        head_parts.append(', '.join(sorted(cats)[:3]))
    if group_name:
        head_parts.append(group_name)
    head_accounts = ' | '.join(head_parts)

    meta_rows = [
        ("Date", date_str),
        ("Divisions", _truncate(divisions, 58)),
        ("Head of Accounts", _truncate(head_accounts, 56)),
    ]
    row_y = mid_y
    for label, val in meta_rows:
        draw.text((pad_x, row_y), label, fill=SLIP_RED, font=f_label)
        lw = draw.textlength(label, font=f_label)
        line_start = pad_x + int(lw) + 18
        line_end = pad_x + left_w
        _draw_dotted_line(draw, line_start, row_y + 28, line_end)
        draw.text((line_start + 8, row_y - 2), val, fill=VALUE_INK, font=f_value)
        row_y += 58

    # Right Serial & KWD / Fils Box
    serial_text = f"S.No.A-{str(bundle.claim_id).zfill(6)}"
    draw.text((amount_x + 40, mid_y - 4), serial_text, fill=SLIP_RED, font=f_serial)

    box_top = mid_y + 54
    box_h = 84
    kwd_w = 260
    fils_w = 160
    draw.text((amount_x + kwd_w // 2 - 30, box_top - 26), "KWD.", fill=SLIP_RED, font=f_small_b)
    draw.text((amount_x + kwd_w + fils_w // 2 - 20, box_top - 26), "Fils", fill=SLIP_RED, font=f_small_b)

    draw.rectangle([amount_x, box_top, amount_x + kwd_w + fils_w, box_top + box_h], outline=SLIP_RED, width=3)
    draw.line([(amount_x + kwd_w, box_top), (amount_x + kwd_w, box_top + box_h)], fill=SLIP_RED, width=3)

    amt_dec = Decimal(str(bundle.total_claimed_amount or '0'))
    kwd_str, fils_str = f"{amt_dec:.3f}".split('.')
    kw = draw.textlength(kwd_str, font=f_amount)
    fw = draw.textlength(fils_str, font=f_amount)
    draw.text((amount_x + (kwd_w - kw) / 2, box_top + 22), kwd_str, fill=VALUE_INK, font=f_amount)
    draw.text((amount_x + kwd_w + (fils_w - fw) / 2, box_top + 22), fils_str, fill=VALUE_INK, font=f_amount)

    # 3. Lower Rounded Details Box
    details_y = mid_y + 182
    details_h = 310
    draw.rounded_rectangle(
        [pad_x, details_y, width - pad_x, details_y + details_h],
        radius=18,
        outline=SLIP_RED,
        width=3,
        fill=(255, 255, 255),
    )

    orig_worker_name = (
        getattr(worker, 'full_name', '')
        or getattr(worker, 'username', '')
        or 'Worker'
    )
    collector_name = (
        getattr(receiving_user, 'full_name', '')
        or getattr(receiving_user, 'username', '')
        or orig_worker_name
    )
    collector_emp_no = getattr(receiving_user, 'employee_no', '') or ''
    collector_display = (
        f"{collector_name} ({collector_emp_no})"
        if collector_emp_no and collector_emp_no not in collector_name
        else collector_name
    )

    if is_alternate_collector:
        recipient_display = (
            (recipient_name or '').strip()
            or f"{collector_display} (On behalf of {orig_worker_name})"
        )
    else:
        worker_name = (recipient_name or '').strip() or orig_worker_name
        emp_no = getattr(worker, 'employee_no', '') or ''
        recipient_display = f"{worker_name} ({emp_no})" if emp_no and emp_no not in worker_name else worker_name

    being_prefix = (
        f"Credit Bill cash settlement for Bundle #{bundle.claim_id}"
        if is_credit_bundle
        else f"Cash settlement for Bundle #{bundle.claim_id}"
    )
    being_text = being_prefix
    if group_name:
        being_text += f" ({group_name})"
    rem_clean = (remarks or bundle.remarks or '').strip()
    if rem_clean:
        being_text += f" — {rem_clean}"

    line1 = _truncate(being_text, 78)
    line2 = ''
    if len(being_text) > 78:
        split_at = being_text.rfind(' ', 0, 78)
        if split_at < 35:
            split_at = 78
        line1 = being_text[:split_at].strip()
        line2 = _truncate(being_text[split_at:].strip(), 84)

    box_rows = [
        ("Payments to Mr./M/s", _truncate(recipient_display, 72)),
        ("The sum of", _truncate(number_to_kwd_words(amt_dec), 84)),
        ("Being", line1),
        ("", line2),
    ]
    by = details_y + 26
    for label, val in box_rows:
        if label:
            draw.text((pad_x + 28, by), label, fill=SLIP_RED, font=f_label)
            lw = draw.textlength(label, font=f_label)
            lx = pad_x + 28 + int(lw) + 18
        else:
            lx = pad_x + 28
        rx = width - pad_x - 28
        _draw_dotted_line(draw, lx, by + 28, rx)
        if val:
            draw.text((lx + 8, by - 2), val, fill=VALUE_INK, font=f_value)
        by += 66

    # 4. OTP Verification Banner Strip
    stamp_y = details_y + details_h + 24
    stamp_h = 56
    draw.rounded_rectangle(
        [pad_x, stamp_y, width - pad_x, stamp_y + stamp_h],
        radius=10,
        outline=STAMP_GREEN,
        width=2,
        fill=STAMP_BG,
    )
    co_txt = f"{cash_office.store_id} - {cash_office.store_name}" if cash_office else "Assigned Cash Office"
    officer_name = getattr(cash_officer, 'full_name', '') or getattr(cash_officer, 'username', '') or 'Cash Officer'
    if otp_record:
        otp_info = (
            f"OTP VERIFIED  •  OTP Ref #{otp_record.otp_id}  •  "
            f"Collection Point: {co_txt}  •  Settled By: {officer_name}  •  {date_str}"
        )
    else:
        otp_info = (
            f"DIGITAL SETTLEMENT  •  Collection Point: {co_txt}  •  "
            f"Settled By: {officer_name}  •  {date_str}"
        )
    draw.text((pad_x + 20, stamp_y + 16), _truncate(otp_info, 118), fill=STAMP_GREEN, font=f_small_b)

    # 5. Bottom Signatures Row (Worker + Cash Officer Signatures)
    sig_row_top = stamp_y + stamp_h + 24
    sig_line_y = height - 76
    col_gap = 120
    col_w = (width - 2 * pad_x - col_gap) // 2
    left_sig_x1 = pad_x
    left_sig_x2 = pad_x + col_w
    right_sig_x1 = left_sig_x2 + col_gap
    right_sig_x2 = width - pad_x

    # Left: Receiver's Signature
    draw.text((left_sig_x1, sig_line_y - 26), "Receiver's Sign", fill=SLIP_RED, font=f_label)
    lw_left = int(draw.textlength("Receiver's Sign", font=f_label))
    _draw_dotted_line(draw, left_sig_x1 + lw_left + 16, sig_line_y, left_sig_x2)
    _paste_fitted_image(
        canvas,
        getattr(receiving_user, 'signature', None),
        (left_sig_x1 + lw_left + 24, sig_row_top, left_sig_x2 - 12, sig_line_y - 6),
        keep_alpha=True,
    )
    sig_caption = (
        f"Received by: {_truncate(collector_display, 44)}"
        if is_alternate_collector
        else (
            f"Office Staff: {_truncate(recipient_display, 46)}"
            if is_credit_bundle
            else f"Worker: {_truncate(recipient_display, 48)}"
        )
    )
    draw.text((left_sig_x1, sig_line_y + 10), sig_caption, fill=MUTED_INK, font=f_small)

    # Right: Cash Officer / Accounts Dept Signature
    draw.text((right_sig_x1, sig_line_y - 26), "Cash Office / Accounts", fill=SLIP_RED, font=f_label)
    lw_right = int(draw.textlength("Cash Office / Accounts", font=f_label))
    _draw_dotted_line(draw, right_sig_x1 + lw_right + 16, sig_line_y, right_sig_x2)
    _paste_fitted_image(
        canvas,
        getattr(cash_officer, 'signature', None),
        (right_sig_x1 + lw_right + 24, sig_row_top, right_sig_x2 - 12, sig_line_y - 6),
        keep_alpha=True,
    )
    draw.text((right_sig_x1, sig_line_y + 10), f"Cash Officer: {_truncate(officer_name, 48)}", fill=MUTED_INK, font=f_small)

    out = io.BytesIO()
    canvas.save(out, format='PNG', optimize=True)
    out.seek(0)
    filename = f"bundle_{bundle.claim_id}_auto_{uuid.uuid4().hex[:10]}.png"
    return filename, ContentFile(out.getvalue())
