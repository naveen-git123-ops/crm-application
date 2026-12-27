import React, { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import axios from 'axios';
import { useAuth } from '@/contexts/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { toast } from 'sonner';
import { Mail, Lock, User, Briefcase, Eye, EyeOff, ShieldCheck, Zap, Users, KeyRound } from 'lucide-react';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { getApiErrorMessage } from '@/lib/apiErrors';

export const Login = () => {
  const [isLogin, setIsLogin] = useState(true);
  const [mode, setMode] = useState('login');
  const [showPassword, setShowPassword] = useState(false);
  const [formData, setFormData] = useState({
    email: '',
    password: '',
    name: '',
    employee_id: '',
    role: 'Employee',
    code: '',
    newPassword: '',
    confirmPassword: '',
  });
  const [loading, setLoading] = useState(false);
  const { login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const returnTo = (() => {
    const from = location.state?.from;
    return typeof from === 'string' && from.startsWith('/') && !from.startsWith('//') ? from : '/dashboard';
  })();

  const getErrorMessage = (error) => {
    const data = error.response?.data;
    
    if (Array.isArray(data?.detail)) {
      return data.detail.map(err => err.msg).join(', ');
    }
    
    if (typeof data?.detail === 'string') {
      return data.detail;
    }
    
    if (typeof data?.message === 'string') {
      return data.message;
    }
    
    return 'Authentication failed';
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setLoading(true);

    try {
      if (mode === 'forgot') {
        const { data } = await axios.post(`${API_ENDPOINT}/auth/forgot-password`, {
          email: formData.email.trim().toLowerCase(),
        });
        toast.success(data?.message || 'Verification code sent to your Telegram');
        setMode('reset');
        return;
      }
      if (mode === 'reset') {
        if (formData.newPassword !== formData.confirmPassword) {
          toast.error('New password and confirmation do not match');
          return;
        }
        const { data } = await axios.post(`${API_ENDPOINT}/auth/reset-password`, {
          email: formData.email.trim().toLowerCase(),
          code: formData.code.trim(),
          new_password: formData.newPassword,
        });
        toast.success(data?.message || 'Password updated');
        setMode('login');
        setIsLogin(true);
        setFormData((prev) => ({ ...prev, password: '', code: '', newPassword: '', confirmPassword: '' }));
        return;
      }
      if (isLogin) {
        await login(formData.email, formData.password);
        toast.success('Login successful!');
      } else {
        await register(formData.email, formData.password, formData.name, formData.employee_id, formData.role);
        toast.success('Registration successful!');
      }
      navigate(returnTo);
    } catch (error) {
      toast.error(mode === 'login' || mode === 'signup' ? getErrorMessage(error) : getApiErrorMessage(error, getErrorMessage(error)));
    } finally {
      setLoading(false);
    }
  };

  const fieldClass =
    'pl-11 h-12 rounded-xl border-input bg-card text-foreground placeholder:text-muted-foreground';

  return (
    <div className="min-h-screen min-h-[100dvh] w-full bg-background pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)]">
      <div className="grid min-h-screen min-h-[100dvh] lg:grid-cols-2">
        <div className="hidden lg:flex flex-col justify-between p-12 bg-gradient-to-br from-[#0a0f24] via-[#131a4d] to-[#2b1d70] text-white relative overflow-hidden">
          <div className="absolute inset-0">
            <div className="absolute -top-24 -right-16 h-80 w-80 rounded-full bg-indigo-500/20 blur-3xl" />
            <div className="absolute bottom-0 left-0 h-96 w-96 rounded-full bg-violet-500/10 blur-3xl" />
            <div className="absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.04)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.04)_1px,transparent_1px)] bg-[size:48px_48px]" />
          </div>
          <div className="relative z-10">
            <div className="inline-flex items-center justify-center rounded-xl bg-white px-3 py-2 shadow-sm">
              <img
                src={`${process.env.PUBLIC_URL}/logo1.png`}
                alt="Company Logo"
                className="h-10 object-contain"
              />
            </div>
            <p className="mt-20 text-xs font-bold uppercase tracking-[0.2em] text-indigo-300">
              Resoline workspace
            </p>
            <h1 className="mt-4 text-5xl font-extrabold leading-[1.1] tracking-tight">
              One operating system
              <span className="block bg-gradient-to-r from-indigo-200 to-violet-300 bg-clip-text text-transparent">for people, sales, and ops.</span>
            </h1>
            <p className="mt-5 text-base text-slate-300 max-w-md leading-relaxed">
              Manage leads, attendance, payroll, and field operations from a single professional workspace.
            </p>
            <div className="mt-12 grid gap-3 max-w-md">
              {[
                { icon: ShieldCheck, label: 'Role-based access', copy: 'Every team sees only what they need.' },
                { icon: Users, label: 'Unified CRM + HR', copy: 'Leads, people, and operations in one place.' },
                { icon: Zap, label: 'Built for daily work', copy: 'Fast, mobile-ready, and consistent.' },
              ].map((item) => (
                <div key={item.label} className="flex items-start gap-4 rounded-2xl border border-white/10 bg-white/[0.06] p-4 backdrop-blur-sm transition-colors hover:bg-white/10">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-400/30 to-violet-400/30 ring-1 ring-white/15">
                    <item.icon className="h-5 w-5 text-indigo-200" />
                  </div>
                  <div>
                    <p className="text-[15px] font-semibold text-white">{item.label}</p>
                    <p className="mt-0.5 text-sm text-slate-400">{item.copy}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="relative z-10 text-sm text-slate-400">
            Secure access · Encrypted sessions · Internal use only
          </div>
        </div>

        <div className="flex items-center justify-center px-4 py-8 sm:px-6 sm:py-12">
          <div className="w-full max-w-[460px]">
            <div className="mb-8 text-center lg:hidden">
              <img
                src={`${process.env.PUBLIC_URL}/logo1.png`}
                alt="Company Logo"
                className="h-12 object-contain mx-auto"
              />
            </div>

            <div className="rounded-3xl border border-border/70 bg-card p-6 sm:p-10 shadow-lift">
              <div className="mb-6">
                <h2 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-foreground">
                  {mode === 'forgot' || mode === 'reset'
                    ? 'Reset your password'
                    : isLogin ? 'Welcome back' : 'Create your account'}
                </h2>
                <p className="text-sm text-muted-foreground mt-1">
                  {mode === 'forgot'
                    ? 'We will send a verification code to your linked Telegram.'
                    : mode === 'reset'
                      ? 'Enter the code from Telegram and choose a new password.'
                      : isLogin ? 'Sign in to continue to your workspace.' : 'Set up access in a few seconds.'}
                </p>
              </div>

              {mode !== 'forgot' && mode !== 'reset' ? (
              <div className="mb-6 grid grid-cols-2 rounded-lg bg-muted p-1">
                <button
                  type="button"
                  onClick={() => { setIsLogin(true); setMode('login'); }}
                  className={`h-10 min-h-[40px] rounded-md text-sm font-semibold transition-all ${
                    isLogin
                      ? 'bg-card text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  Login
                </button>
                <button
                  type="button"
                  onClick={() => { setIsLogin(false); setMode('login'); }}
                  className={`h-10 min-h-[40px] rounded-md text-sm font-semibold transition-all ${
                    !isLogin
                      ? 'bg-card text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  Sign Up
                </button>
              </div>
              ) : null}

              <form onSubmit={handleSubmit} className="space-y-4">
                {!isLogin && mode === 'login' && (
                  <>
                    <div className="relative">
                      <Briefcase className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                      <Input
                        id="employee_id"
                        data-testid="employee-id-input"
                        value={formData.employee_id}
                        onChange={(e) => setFormData({ ...formData, employee_id: e.target.value })}
                        required
                        placeholder="Employee ID"
                        className={fieldClass}
                      />
                    </div>

                    <div className="relative">
                      <User className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                      <Input
                        id="name"
                        data-testid="name-input"
                        value={formData.name}
                        onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                        required
                        placeholder="Full Name"
                        className={fieldClass}
                      />
                    </div>
                  </>
                )}

                <div className="relative">
                  <Mail className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    id="email"
                    type="email"
                    data-testid="email-input"
                    value={formData.email}
                    onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                    required
                    placeholder="Email address"
                    className={fieldClass}
                    disabled={mode === 'reset'}
                  />
                </div>

                {mode === 'reset' && (
                  <div className="relative">
                    <KeyRound className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <Input
                      id="code"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      value={formData.code}
                      onChange={(e) => setFormData({ ...formData, code: e.target.value })}
                      required
                      placeholder="6-digit Telegram code"
                      className={fieldClass}
                    />
                  </div>
                )}

                {mode === 'login' && (
                <div className="relative">
                  <Lock className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    id="password"
                    type={showPassword ? 'text' : 'password'}
                    data-testid="password-input"
                    value={formData.password}
                    onChange={(e) => setFormData({ ...formData, password: e.target.value })}
                    required
                    placeholder="Password"
                    className={`${fieldClass} pr-11`}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
                )}

                {mode === 'reset' && (
                  <>
                    <div className="relative">
                      <Lock className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                      <Input aria-label="New password"
                        type={showPassword ? 'text' : 'password'}
                        value={formData.newPassword}
                        onChange={(e) => setFormData({ ...formData, newPassword: e.target.value })}
                        required
                        minLength={6}
                        placeholder="New password"
                        className={`${fieldClass} pr-11`}
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                      >
                        {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                    </div>
                    <div className="relative">
                      <Lock className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                      <Input aria-label="Confirm new password"
                        type={showPassword ? 'text' : 'password'}
                        value={formData.confirmPassword}
                        onChange={(e) => setFormData({ ...formData, confirmPassword: e.target.value })}
                        required
                        minLength={6}
                        placeholder="Confirm new password"
                        className={fieldClass}
                      />
                    </div>
                  </>
                )}

                {isLogin && mode === 'login' && (
                  <div className="flex justify-end -mt-1">
                    <button
                      type="button"
                      onClick={() => setMode('forgot')}
                      className="text-sm font-semibold text-primary hover:text-primary/80"
                    >
                      Forgot password?
                    </button>
                  </div>
                )}

                <Button
                  type="submit"
                  disabled={loading}
                  className="w-full h-12 rounded-xl text-base"
                  data-testid="submit-button"
                >
                  {loading
                    ? 'Processing...'
                    : mode === 'forgot'
                      ? 'Send Telegram code'
                      : mode === 'reset'
                        ? 'Update password'
                        : isLogin ? 'Continue' : 'Create account'}
                </Button>

                {mode === 'forgot' || mode === 'reset' ? (
                  <p className="text-sm text-muted-foreground text-center pt-1">
                    {mode === 'reset' ? (
                      <button type="button" onClick={() => setMode('forgot')} className="font-semibold text-primary hover:text-primary/80">
                        Resend code
                      </button>
                    ) : null}
                    {mode === 'reset' ? ' · ' : null}
                    <button
                      type="button"
                      onClick={() => { setMode('login'); setIsLogin(true); }}
                      className="font-semibold text-primary hover:text-primary/80"
                    >
                      Back to login
                    </button>
                  </p>
                ) : (
                <p className="text-sm text-muted-foreground text-center pt-1">
                  {isLogin ? "Don't have an account? " : 'Already have an account? '}
                  <button
                    type="button"
                    onClick={() => setIsLogin(!isLogin)}
                    className="font-semibold text-primary hover:text-primary/80"
                  >
                    {isLogin ? 'Sign up' : 'Log in'}
                  </button>
                </p>
                )}
              </form>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
