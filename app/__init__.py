#    -*- coding: utf-8 -*-
from flask import Flask
from flask_bootstrap import Bootstrap
from flask_mail import Mail
from flask_moment import Moment
from flask_sqlalchemy import SQLAlchemy
#from flask_login import LoginManager
from flask_pagedown import PageDown
from flask_babel import Babel
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from config import config
from flask_dance.contrib.github import make_github_blueprint
bootstrap = Bootstrap()
mail = Mail()
moment = Moment()
db = SQLAlchemy()
pagedown = PageDown()
mybabel = Babel()
limiter = Limiter(key_func=get_remote_address)
api_limit = limiter.shared_limit("20 per minute", scope="api")
#login_manager = LoginManager()
#login_manager.session_protection = 'strong'
#login_manager.login_view = 'auth.login'
github_bp = make_github_blueprint(scope=["repo"], redirect_to="main.login")


def create_app(config_name):
    app = Flask(__name__)
    app.config.from_object(config[config_name])
    config[config_name].init_app(app)

    bootstrap.init_app(app)
    mail.init_app(app)
    moment.init_app(app)
    db.init_app(app)
    #login_manager.init_app(app)
    pagedown.init_app(app)
    limiter.init_app(app)

    from .main.views import get_locale
    mybabel.init_app(app, locale_selector=get_locale)

    from . import search_db
    search_db.init_app(app)

    if not app.debug and not app.testing and not app.config['SSL_DISABLE']:
        from flask_sslify import SSLify
        sslify = SSLify(app)

    from .main import main as main_blueprint
    app.register_blueprint(main_blueprint)

    # from .auth import auth as auth_blueprint
    # app.register_blueprint(auth_blueprint, url_prefix='/auth')

    from .api_1_0 import api as api_1_0_blueprint
    app.register_blueprint(api_1_0_blueprint, url_prefix='/api/v1.0')

    app.register_blueprint(github_bp, url_prefix="/login")

    return app
