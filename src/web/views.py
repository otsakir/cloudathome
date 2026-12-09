import subprocess

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User, Group
from django.contrib.auth.views import LoginView as AuthLoginView
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render, get_object_or_404
from django.views.generic import FormView, TemplateView, View

from core.models import Home
from core.services import ElevatedOperations, HAProxyService, get_listening_ports, release_home
from core.ssh.manage_home import tunnel_manager
from web.forms import SignupForm, UpdatePublicKeyForm
from web.services import HomeConfigService, cloudserver_url, ssh_host, ssh_host_key_fingerprints


class HomeOwnerMixin(LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not request.user.groups.filter(name='homeowner').exists():
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class LandingView(TemplateView):
    template_name = 'web/landing.html'


class GuidesView(TemplateView):
    template_name = 'web/guides.html'


class SignupView(FormView):
    template_name = 'web/signup.html'
    form_class = SignupForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('dashboard')
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = User.objects.create_user(
            username=form.cleaned_data['username'],
            email=form.cleaned_data['email'],
            first_name=form.cleaned_data['full_name'],
            password=form.cleaned_data['password'],
            is_active=False,
        )
        user.groups.add(Group.objects.get(name='homeowner'))
        return redirect('signup_pending')


class SignupPendingView(TemplateView):
    template_name = 'web/signup_pending.html'


class LoginView(AuthLoginView):
    template_name = 'web/login.html'


# Ports a URL may leave implicit, as browsers/curl do.
_IMPLICIT_PORTS = {'http': 80, 'https': 443}


def public_address(mapping, tcp_host):
    """The address a visitor reaches a mapping at, e.g. http://a.example.com:8080.
    TCP mappings have no hostname of their own -- they're reached on the
    cloud's own host, at their public port."""
    scheme = mapping['scheme']
    host = tcp_host if scheme == 'tcp' else mapping['host']
    port = mapping.get('public_port')
    if port is None or _IMPLICIT_PORTS.get(scheme) == port:
        return f'{scheme}://{host}'
    return f'{scheme}://{host}:{port}'


class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = 'web/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        home = Home.objects.filter(user=self.request.user).first()
        context['home'] = home
        context['cloudserver_url'] = cloudserver_url(self.request)
        context['ssh_host'] = ssh_host(self.request)
        context['ssh_port'] = settings.CAH_SSH_PORT
        context['ssh_host_keys'] = ssh_host_key_fingerprints()
        if home:
            port_base = tunnel_manager.get_home_port_base(home.home_index)
            port_count = tunnel_manager.config.TUNNEL_PORTS_PER_HOME
            mappings = HAProxyService.get_home_mappings(
                port_base,
                port_count,
                tcp_public_port_base=tunnel_manager.get_home_tcp_public_port_base(home.home_index),
                tcp_public_port_count=tunnel_manager.config.TCP_PUBLIC_PORTS_PER_HOME,
            )
            tcp_ports = {m['tunnel_port'] for m in mappings if m['scheme'] == 'tcp'}
            http_ports = {m['tunnel_port'] for m in mappings if m['scheme'] != 'tcp'}
            listening = get_listening_ports()
            public_host = ssh_host(self.request)
            for mapping in mappings:
                mapping['tunnel_up'] = mapping['tunnel_port'] in listening
                mapping['public_address'] = public_address(mapping, public_host)
            context['mappings'] = mappings
            context['tunnel_port_first'] = port_base
            context['tunnel_port_last'] = port_base + port_count - 1
            context['tunnel_port_count'] = port_count
            context['tunnel_ports_used'] = len(tcp_ports | http_ports)
            context['tunnel_ports_used_tcp'] = len(tcp_ports)
            context['tunnel_ports_used_http'] = len(http_ports)
        return context


class EditHomeView(HomeOwnerMixin, FormView):
    template_name = 'web/edit_home.html'
    form_class = UpdatePublicKeyForm

    def get_home(self):
        return get_object_or_404(Home, user=self.request.user)

    def get_initial(self):
        return {'public_key': self.get_home().public_key}

    def form_valid(self, form):
        home = self.get_home()
        try:
            ElevatedOperations.update_home_user_key(
                home.home_index,
                self.request.user.username,
                form.cleaned_data['public_key'],
            )
        except subprocess.CalledProcessError:
            messages.error(self.request, 'Failed to update public key.')
            return redirect('dashboard')

        home.public_key = form.cleaned_data['public_key']
        home.save()

        messages.success(self.request, 'Public key updated.')
        return redirect('dashboard')


class ReleaseHomeView(HomeOwnerMixin, TemplateView):
    template_name = 'web/release_home.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['home'] = get_object_or_404(Home, user=self.request.user)
        return context

    def post(self, request, *args, **kwargs):
        home = get_object_or_404(Home, user=request.user)
        try:
            release_home(home)
        except subprocess.CalledProcessError:
            messages.error(request, 'Failed to remove tunnel user.')
            return redirect('dashboard')

        messages.success(request, 'Home released.')
        return redirect('dashboard')


class RotateTokenView(HomeOwnerMixin, TemplateView):
    """Generates a fresh API token, whether or not a home is registered yet.
    rotate_token() deletes any existing token first, so this is also how a
    user gets their very first token -- there's no separate "generate" flow."""
    template_name = 'web/rotate_token.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['home'] = Home.objects.filter(user=self.request.user).first()
        return context

    def post(self, request, *args, **kwargs):
        home = Home.objects.filter(user=request.user).first()
        token = HomeConfigService.rotate_token(request.user)
        messages.success(request, 'Token rotated. The old token no longer works.')
        return render(request, 'web/token_rotated.html', {
            'home': home,
            'token': token.key,
            'cloudserver_url': cloudserver_url(request),
        })


