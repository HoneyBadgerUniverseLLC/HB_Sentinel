# Homebrew formula. `python3 packaging/build.py source` writes the filled-in copy to
# dist/hb-briefing.rb, with the version and the real checksum of the release tarball.
#
#   brew tap James-HoneyBadger/hb-briefing https://github.com/HoneyBadgerUniverseLLC/HB_Sentinel
#   brew install hb-briefing
class HbBriefing < Formula
  include Language::Python::Virtualenv

  desc "Local-first news and regulatory signal monitor with dossiers and actions"
  homepage "https://github.com/HoneyBadgerUniverseLLC/HB_Sentinel"
  url "https://github.com/HoneyBadgerUniverseLLC/HB_Sentinel/releases/download/v@VERSION@/hb-briefing-@VERSION@.tar.gz"
  sha256 "@SHA256@"
  license "MIT"

  depends_on "python@3.12"
  depends_on "python-tk@3.12"

  # The only third-party runtime dependency is a pure-Python .env reader.
  resource "python-dotenv" do
    url "https://files.pythonhosted.org/packages/bc/57/e84d88dfe0aec03b7a2d4327012c1627ab5f03652216c63d49846d7a6c58/python-dotenv-1.0.1.tar.gz"
    sha256 "e324ee90a023d808f1959c46bcbc04446a10ced277783dc6ee09987c37ec10ca"
  end

  def install
    venv = virtualenv_create(libexec, "python3.12")
    venv.pip_install resource("python-dotenv")
    libexec.install Dir["*.py"], "profiles", "docs", *Dir["*.example"], "README.md", "CHANGELOG.md", "hb-classic-banner.svg", "LICENSE"

    %w[hb-briefing:hbnscan_gui.py hb-briefing-cli:hbnscan.py
       hb-briefing-web:hbnweb.py hb-briefing-tui:hbntui.py].each do |pair|
      name, script = pair.split(":")
      (bin/name).write <<~SH
        #!/bin/sh
        set -e
        if (case "${HB_SENTINEL_HOME:-}${HB_BRIEFING_HOME:-}${WATCHDOG_HOME:-}" in *[![:space:]]*) exit 1;; esac); then
          _legacy="$HOME/Library/Application Support/HB Briefing"
          if [ -d "$_legacy" ]; then
            export HB_BRIEFING_HOME="$_legacy"
          else
            export HB_SENTINEL_HOME="$HOME/Library/Application Support/HB Sentinel"
          fi
        fi
        exec "#{libexec}/bin/python" "#{libexec}/#{script}" "$@"
      SH
      (bin/name).chmod 0755
    end
  end

  test do
    assert_match "Reclassify", shell_output("#{bin}/hb-briefing-cli --reclassify --dry-run 2>&1")
  end
end
