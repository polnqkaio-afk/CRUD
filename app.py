import os
import secrets
from pathlib import Path
from uuid import uuid4
from functools import wraps
from io import BytesIO
from decimal import Decimal
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for, send_from_directory
from sqlalchemy import create_engine, select, func, or_
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
from PIL import Image, ImageOps, UnidentifiedImageError
from models import Base, Product
from validation import validate_product


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),
                      DATABASE_URL=os.environ.get('DATABASE_URL', 'sqlite:///' + str(Path(app.instance_path) / 'loja.db')),
                      ADMIN_PASSWORD_HASH=os.environ.get('ADMIN_PASSWORD_HASH', ''),
                      UPLOAD_FOLDER=Path(app.instance_path) / 'uploads', MAX_CONTENT_LENGTH=6 * 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                      SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1')
    if config:
        app.config.update(config)
    Path(app.instance_path).mkdir(exist_ok=True)
    uploads = Path(app.config['UPLOAD_FOLDER'])
    uploads.mkdir(parents=True, exist_ok=True)
    engine = create_engine(app.config['DATABASE_URL'])
    DB = sessionmaker(engine, expire_on_commit=False)
    app.extensions['db_session'] = DB

    @app.cli.command('init-db')
    def init_db():
        Base.metadata.create_all(engine)
        print('Banco inicializado.')

    @app.cli.command('seed')
    def seed():
        Base.metadata.create_all(engine)
        with DB.begin() as db:
            if db.scalar(select(func.count(Product.id))):
                print('Banco já contém produtos; nenhum dado alterado.')
                return
            for name, price, image in [('Televisor', '799.90', 'demo/tv.webp'), ('Produto demonstrativo', '149.90', 'demo/img1.webp')]:
                db.add(Product(name=name, price=price, stock=10, category='Demonstração', image=image))
        print('Produtos de demonstração cadastrados.')

    def csrf_token():
        if 'csrf' not in session:
            session['csrf'] = secrets.token_hex(32)
        return session['csrf']

    app.jinja_env.globals['csrf_token'] = csrf_token

    @app.before_request
    def protect_post():
        if request.method == 'POST':
            token = session.get('csrf', '')
            supplied = request.form.get('csrf_token', '')
            if not token or not secrets.compare_digest(token.encode(), supplied.encode()):
                abort(400, 'Formulário expirado ou inválido.')

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        response.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data:; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        if app.config['SESSION_COOKIE_SECURE']:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return response

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get('admin'):
                return redirect(url_for('login'))
            return view(*args, **kwargs)
        return wrapped
        
    @app.template_filter('money')
    def money(value):
        return 'R$ ' + f'{value:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.')

    def get_product(db, product_id):
        product = db.get(Product, product_id)
        if product is None:
            abort(404)
        return product
    
    def save_image(file):
        if not file or not file.filename:
            return None
        try:
            with Image.open(file.stream) as img:
                if img.format not in ('JPEG', 'PNG', 'WEBP') or img.width * img.height > 16_000_000:
                    raise ValueError('Use JPG, PNG ou WebP de até 16 megapixels.')
                img = ImageOps.exif_transpose(img).convert('RGB')
                img.thumbnail((1200, 1200))
                buffer = BytesIO()
                img.save(buffer, 'JPEG', quality=85)
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
            raise ValueError('Imagem inválida.') from None
        name = uuid4().hex + '.jpg'
        (uploads / name).write_bytes(buffer.getvalue())
        return name

    def remove_image(name):
        if name and '/' not in name and '\\' not in name:
            try:
                (uploads / name).unlink(missing_ok=True)
            except OSError:
                app.logger.exception('Não foi possível remover a imagem antiga.')

    @app.route('/')
    def index():
        q = request.args.get('q', '').strip()[:200]
        min_price_raw = request.args.get('min_price', '').strip()
        max_price_raw = request.args.get('max_price', '').strip()
        page = max(1, request.args.get('page', 1, type=int))
        try:
            min_price = Decimal(min_price_raw.replace(',', '.')) if min_price_raw else None
            max_price = Decimal(max_price_raw.replace(',', '.')) if max_price_raw else None
            for label, value in (('mínimo', min_price), ('máximo', max_price)):
                if value is not None and (
                    not value.is_finite()
                    or value < 0
                    or value > Decimal('9999999999.99')
                    or value != value.quantize(Decimal('0.01'))
                ):
                    raise ValueError(f'Preço {label} inválido.')
            if min_price is not None and max_price is not None and min_price > max_price:
                raise ValueError('O preço mínimo não pode ser maior que o preço máximo.')
        except (ValueError, ArithmeticError):
            return render_template(
                'index.html', products=[], q=q, page=1, pages=1, total=0,
                min_price=min_price_raw, max_price=max_price_raw,
                filter_error='Informe uma faixa de preços válida.',
            ), 400
        with DB() as db:
            query = select(Product)
            if q:
                fields = (Product.name, Product.brand, Product.category, Product.description)
                for term in q.split():
                    query = query.where(or_(*(field.contains(term, autoescape=True) for field in fields)))
            if min_price is not None:
                query = query.where(Product.price >= min_price)
            if max_price is not None:
                query = query.where(Product.price <= max_price)
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            pages = max(1, (total + 11) // 12)
            page = min(page, pages)
            products = db.scalars(query.order_by(Product.id.desc()).offset((page-1)*12).limit(12)).all()
        return render_template(
            'index.html', products=products, q=q, page=page, pages=pages, total=total,
            min_price=min_price_raw, max_price=max_price_raw, filter_error=None,
        )

    @app.route('/produto/<int:product_id>')
    def detail(product_id):
        with DB() as db:
            return render_template('detail.html', product=get_product(db, product_id))

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if request.method == 'POST':
            password_hash = app.config['ADMIN_PASSWORD_HASH']
            if password_hash and check_password_hash(password_hash, request.form.get('password', '')):
                session.clear()
                session['admin'] = True
                return redirect(url_for('index'))
            flash('Senha inválida ou administrador não configurado.', 'error')
        return render_template('login.html')

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('index'))
    
    @app.route('/produto/novo', methods=['GET', 'POST'])
    @app.route('/produto/<int:product_id>/editar', methods=['GET', 'POST'])
    @admin_required
    def edit(product_id=None):
        with DB() as db:
            product = get_product(db, product_id) if product_id is not None else None
            if request.method == 'POST':
                new_image = None
                old_image = product.image if product else None
                try:
                    data = validate_product(request.form)
                    new_image = save_image(request.files.get('image'))
                    if new_image:
                        data['image'] = new_image
                    elif request.form.get('remove_image'):
                        data['image'] = None
                    if product is None:
                        product = Product(**data)
                        db.add(product)
                    else:
                        for key, value in data.items():
                            setattr(product, key, value)
                    db.commit()
                except (ValueError, SQLAlchemyError, OSError) as error:
                    db.rollback()
                    remove_image(new_image)
                    if not isinstance(error, ValueError):
                        app.logger.exception('Falha ao salvar produto.')
                    flash(str(error) if isinstance(error, ValueError) else 'Não foi possível salvar o produto.', 'error')
                    return render_template('form.html', product=product if product_id is not None else None, values=request.form), 400
                if 'image' in data and old_image != data['image']:
                    remove_image(old_image)
                flash('Produto salvo com sucesso.', 'success')
                return redirect(url_for('detail', product_id=product.id))
            return render_template('form.html', product=product, values=None)
    
    @app.route('/produto/<int:product_id>/excluir', methods=['GET', 'POST'])
    @admin_required
    def delete(product_id):
        with DB() as db:
            product = get_product(db, product_id)
            if request.method == 'POST':
                image = product.image
                db.delete(product)
                db.commit()
                remove_image(image)
                flash('Produto excluído.', 'success')
                return redirect(url_for('index'))
            return render_template('delete.html', product=product)

    @app.route('/uploads/<filename>')
    def uploaded(filename):
        return send_from_directory(uploads, filename, mimetype='image/jpeg')

    @app.errorhandler(404)
    @app.errorhandler(400)
    @app.errorhandler(413)
    def error_page(error):
        return render_template('erro.html', error=error), error.code

    return app


app = create_app()
