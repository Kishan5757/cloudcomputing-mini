"""Authentication blueprint for login, registration, and logout."""

from datetime import datetime
import re
from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import SQLAlchemyError

from models import db
from models.user import User

auth_bp = Blueprint('auth', __name__)

EMAIL_REGEX = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _is_safe_redirect_url(target):
    """Ensure next redirect URLs stay on the same host."""
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.netloc and not parsed.scheme and target.startswith('/')


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """Authenticate a user with username or email and start a Flask-Login session."""
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        identifier = (
            request.form.get('username')
            or request.form.get('email')
            or ''
        ).strip()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))

        if not identifier or not password:
            flash('Please enter both username/email and password.', 'warning')
            return render_template('login.html'), 400

        user = User.query.filter(
            (User.username == identifier) | (User.email == identifier.lower())
        ).first()

        if user is None or not user.check_password(password):
            flash('Invalid username/email or password.', 'danger')
            return render_template('login.html'), 401

        if not user.is_active:
            flash('Your account has been deactivated. Contact an administrator.', 'danger')
            return render_template('login.html'), 403

        try:
            user.last_login = datetime.utcnow()
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()

        login_user(user, remember=remember)
        flash(f'Welcome back, {user.username}!', 'success')

        next_page = request.args.get('next')
        if _is_safe_redirect_url(next_page):
            return redirect(next_page)
        return redirect(url_for('dashboard.index'))

    return render_template('login.html')


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    """Validate and register a new user account."""
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password')

        errors = []
        if not username or len(username) < 3:
            errors.append('Username must be at least 3 characters long.')
        if not email or not EMAIL_REGEX.match(email):
            errors.append('Please enter a valid email address.')
        if not password or len(password) < 6:
            errors.append('Password must be at least 6 characters long.')
        if confirm_password is not None and password != confirm_password:
            errors.append('Passwords do not match.')

        if errors:
            for err in errors:
                flash(err, 'warning')
            return render_template('register.html'), 400

        existing_user = User.query.filter(
            (User.username == username) | (User.email == email)
        ).first()
        if existing_user:
            flash('An account with that username or email already exists.', 'danger')
            return render_template('register.html'), 409

        try:
            user = User(username=username, email=email, role='user', is_active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash('An error occurred while creating your account. Please try again.', 'danger')
            return render_template('register.html'), 500

        flash('Registration successful! Please log in with your new account.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html')


@auth_bp.route('/logout')
@login_required
def logout():
    """Log out the current user and redirect to the login page."""
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))
