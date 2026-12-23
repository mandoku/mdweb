#    -*- coding: utf-8 -*-
from flask import Blueprint
from .. import api_limit

api = Blueprint('api', __name__)
api_limit(api)

from . import mdapi
#authentication, errors
