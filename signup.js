(function () {
  var form = document.getElementById("signupForm");
  var messageEl = document.getElementById("signupMessage");
  var submitBtn = document.getElementById("signupSubmit");
  var roleInput = document.getElementById("role");
  var loginLink = document.getElementById("loginLink");
  var selectedRole = null;
  var params = new URLSearchParams(location.search);
  var portal = params.get("portal");
  var portalPaths = {"as-plumbing":"as-plumbing-rhw.html?application=RHW","chipotle":"chipotle-rhw.html?application=RHW"};
  var portalPath = portalPaths[portal] || "";
  // These values prepare a form; the server still controls approval and access.
  ["fullName","email","company"].forEach(function(id){
    var input=document.getElementById(id),value=params.get(id);
    if(input&&value) input.value=value.slice(0,Number(input.maxLength)||160);
  });
  function loginHref(role){var href = "login.html?role="+encodeURIComponent(role)+(portalPath?"&portal="+encodeURIComponent(portal):"");
    return window.NovaraReturn ? NovaraReturn.withNext(href, NovaraReturn.getNext()) : href;}


  if (window.NovaraRole) {
    selectedRole = NovaraRole.captureRoleFromQuery() || "aem";
    NovaraRole.setSelectedRole(selectedRole);

    var roleLabelEl = document.getElementById("selectedRoleLabel");
    if (roleLabelEl) {
      roleLabelEl.textContent =
        "Signing up as " + NovaraRole.getRoleLabel(selectedRole);
      roleLabelEl.hidden = false;
    }

    if (roleInput) {
      roleInput.value = NovaraRole.getRoleLabel(selectedRole);
    }

    if (loginLink) {
      loginLink.href = loginHref(selectedRole);
    }
  } else if (roleInput) {
    roleInput.value = "AEM";
    selectedRole = "aem";
  }

  function setMessage(text, isError) {
    if (!messageEl) return;
    messageEl.textContent = text || "";
    messageEl.classList.toggle("is-error", Boolean(isError));
    messageEl.classList.toggle("is-success", Boolean(text) && !isError);
  }

  var togglePassword = document.getElementById("togglePassword");
  var passwordInput = document.getElementById("password");
  if (togglePassword && passwordInput) {
    togglePassword.addEventListener("click", function () {
      var type =
        passwordInput.getAttribute("type") === "password" ? "text" : "password";
      passwordInput.setAttribute("type", type);
      togglePassword.textContent = type === "password" ? "Show" : "Hide";
    });
  }

  if (!form) {
    return;
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    setMessage("");

    var fullName = String(
      (document.getElementById("fullName") || {}).value || ""
    ).trim();
    var email = String((document.getElementById("email") || {}).value || "")
      .trim()
      .toLowerCase();
    var password = String(
      (document.getElementById("password") || {}).value || ""
    );
    var confirmPassword = String(
      (document.getElementById("confirmPassword") || {}).value || ""
    );
    var company = String(
      (document.getElementById("company") || {}).value || ""
    ).trim();
    var role =
      (window.NovaraRole &&
        (NovaraRole.getSelectedRole() || selectedRole)) ||
      selectedRole ||
      "aem";

    if (!fullName) {
      setMessage("Full name is required.", true);
      return;
    }
    if (!email || email.indexOf("@") === -1) {
      setMessage("Enter a valid email address.", true);
      return;
    }
    if (password.length < 8) {
      setMessage("Password must be at least 8 characters.", true);
      return;
    }
    if (password !== confirmPassword) {
      setMessage("Password and Confirm Password must match.", true);
      return;
    }

    if (!window.NovaraApi || typeof NovaraApi.signupUser !== "function") {
      setMessage("API client is unavailable.", true);
      return;
    }

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Creating…";
    }

    NovaraApi.signupUser({
      FullName: fullName,
      Email: email,
      Password: password,
      Role: role,
      Company: company,
    })
      .then(function (result) {
        var user = result && result.user;
        var status = user && user.status;
        if (status === "Active") {
          setMessage(
            "Account created and activated. You can sign in now.",
            false
          );
          window.setTimeout(function () {
            window.location.href =
              loginHref(role);
          }, 1200);
          return;
        }
        setMessage(
          "Account created. It is Pending until an AEM admin approves it." +
            (window.NovaraReturn && NovaraReturn.getNext() ? " After approval, return to Start Onboarding or use the sign-in link on this page to continue." : ""),
          false
        );
        form.reset();
        if (roleInput && window.NovaraRole) {
          roleInput.value = NovaraRole.getRoleLabel(role);
        }
        var roleLabelEl = document.getElementById("selectedRoleLabel");
        if (roleLabelEl && window.NovaraRole) {
          roleLabelEl.textContent =
            "Signing up as " + NovaraRole.getRoleLabel(role);
          roleLabelEl.hidden = false;
        }
      })
      .catch(function (err) {
        var message=(err && err.message)||"Sign-up failed.";
        if(/already registered/i.test(message))message="This email already has an account. Use its existing login, or enter a different email for this test account.";
        setMessage(message,true);
      })
      .finally(function () {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = "Create Account";
        }
      });
  });
})();
