// Keep visibility local to the form; revealed fields must still be cleared.
export function clearPasswordInputs(root) {
  for (const field of root.querySelectorAll('input[type="password"], input[data-password-toggle]')) {
    field.value = '';
    field.type = 'password';
    const button = field.parentElement.querySelector('.password-toggle');
    if (button) {
      button.setAttribute('aria-pressed', 'false');
      button.setAttribute('aria-label', button.dataset.showLabel);
      button.querySelector('.eye-slash').setAttribute('hidden', '');
    }
  }
}

export function enhancePasswordInputs(root) {
  for (const field of root.querySelectorAll('input[type="password"]')) {
    const label = field.closest('label');
    const name = label.textContent.trim().toLowerCase();
    const wrapper = document.createElement('span');
    wrapper.className = 'password-input';
    field.id ||= field.form.id + '-' + field.name;
    label.htmlFor = field.id;
    label.after(wrapper);
    wrapper.append(field);
    field.dataset.passwordToggle = '';
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'password-toggle';
    button.dataset.showLabel = 'Show ' + name;
    button.setAttribute('aria-label', button.dataset.showLabel);
    button.setAttribute('aria-pressed', 'false');
    button.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="eye-slash" d="m3 3 18 18" hidden/></svg>';
    button.addEventListener('click', () => {
      const show = field.type === 'password';
      field.type = show ? 'text' : 'password';
      button.setAttribute('aria-pressed', String(show));
      button.setAttribute('aria-label', (show ? 'Hide ' : 'Show ') + name);
      button.querySelector('.eye-slash').toggleAttribute('hidden', !show);
    });
    wrapper.append(button);
  }
  for (const form of root.querySelectorAll('form')) {
    form.addEventListener('reset', () => clearPasswordInputs(form));
  }
}
