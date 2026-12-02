from decimal import Decimal, InvalidOperation


def decimal_field(value, label, maximum):
    try:
        number = Decimal(value.strip().replace(',', '.'))
        if not number.is_finite() or not 0 <= number <= maximum or number != number.quantize(Decimal('0.01')):
            raise ValueError
        return number
    except (InvalidOperation, ValueError):
        raise ValueError(f'{label}: informe um número válido com até duas casas decimais.') from None


def validate_product(form):
    data = {key: form.get(key, '').strip() for key in ('name', 'brand', 'category', 'description')}
    if not data['name']:
        raise ValueError('Informe o nome do produto.')
    if any(len(data[k]) > 200 for k in ('name', 'brand', 'category')) or len(data['description']) > 5000:
        raise ValueError('Texto acima do limite permitido.')
    data['price'] = decimal_field(form.get('price', ''), 'Preço', Decimal('9999999999.99'))
    try:
        data['stock'] = int(form.get('stock', ''))
        if not 0 <= data['stock'] <= 2147483647:
            raise ValueError
    except ValueError:
        raise ValueError('Informe uma quantidade inteira e não negativa.') from None
    rating = form.get('rating', '').strip()
    data['rating'] = decimal_field(rating, 'Avaliação', Decimal('5')) if rating else None
    return data