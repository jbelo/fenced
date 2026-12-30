{
  description = "Opt-in Fenced host tools for macOS ARM64 and Linux ARM64/AMD64";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "aarch64-darwin" "aarch64-linux" "x86_64-linux" ];
      forSystems = nixpkgs.lib.genAttrs systems;
      environment = system:
        let
          pkgs = import nixpkgs { inherit system; };
          lib = pkgs.lib;
          hostPython = pkgs.python3.withPackages (ps: [ ps.pyyaml ]);
          tools = with pkgs; [
            bashInteractive git tmux neovim hostPython rsync gnumake docker-client
            openssh openssl coreutils findutils gnused gnugrep gawk
          ];
          toolPath = lib.makeBinPath tools;
          # Keep the legacy install layout, including sibling launchers and hooks.
          # Include only intentional regular files, never a workspace or profile.
          launchers = [
            "run-shell" "story-shell" "meta-shell" "agent-status"
            "agent-vm-status" "agent-docker-usage" "agent-container-stats"
          ];
          regularFiles = dir:
            if builtins.pathExists dir then
              map (name: dir + "/${name}")
                (builtins.attrNames (lib.filterAttrs (_: type: type == "regular")
                  (builtins.readDir dir)))
            else [];
          extraDirs = map (name: ./extras + "/${name}")
            (builtins.attrNames (lib.filterAttrs (_: type: type == "directory")
              (builtins.readDir ./extras)));
          hostCommands = lib.concatMap (dir: regularFiles (dir + "/host-bin")) extraDirs;
          hooks = builtins.filter (path: lib.hasSuffix ".sh" (toString path))
            (lib.concatMap (dir: regularFiles (dir + "/run-shell.d")) extraDirs);
          commands = map (name: ./bin + "/${name}") launchers ++ regularFiles ./host/bin ++ hostCommands;
          names = map builtins.baseNameOf commands;
          hookNames = map builtins.baseNameOf hooks;
          installFile = mode: destination: path: ''
            install -m ${mode} ${lib.escapeShellArg "${path}"} "$out/${destination}/${builtins.baseNameOf path}"
          '';
          launchersPackage = assert builtins.length names == builtins.length (lib.unique names);
            assert builtins.length hookNames == builtins.length (lib.unique hookNames);
            pkgs.stdenvNoCC.mkDerivation {
              pname = "fenced-host-launchers";
              version = "0.1.0";
              dontUnpack = true;
              nativeBuildInputs = [ pkgs.makeWrapper ];
              buildInputs = [ pkgs.bash hostPython ];
              installPhase = ''
                mkdir -p "$out/bin/run-shell.d" "$out/lib/host-extras" "$out/lib/model-capabilities"
                ${lib.concatMapStrings (dir: if builtins.pathExists (dir + "/model-capability.json") then "install -m 0644 ${dir}/model-capability.json $out/lib/model-capabilities/${builtins.baseNameOf dir}.json\n" else "") extraDirs}
                ${lib.concatMapStrings (dir: if builtins.pathExists (dir + "/lifecycle.py") then "install -m 0644 ${dir}/lifecycle.py $out/lib/model-capabilities/${builtins.baseNameOf dir}.py\n" else "") extraDirs}
                install -m 0644 ${./host/lib/fenced_feedback_timer.py} "$out/lib/fenced_feedback_timer.py"
                install -m 0644 ${./host/lib/fenced_feedback_transport.py} "$out/lib/fenced_feedback_transport.py"
                install -m 0644 ${./host/lib/fenced_feedback.py} "$out/lib/fenced_feedback.py"
                install -m 0644 ${./host/lib/fenced_home_setup.py} "$out/lib/fenced_home_setup.py"
                mkdir -p "$out/lib/home-setup"
                ${lib.concatMapStrings (path: "install -m 0644 ${path} $out/lib/home-setup/${builtins.baseNameOf path}\n") [ ./scripts/install-agent-pi.sh ./scripts/pi-managed-layout.sh ./scripts/install-agent-tmux.sh ./scripts/pi-version ./config/tmux.conf ]}
                install -m 0644 ${./host/lib/fenced_impact.py} "$out/lib/fenced_impact.py"
                install -m 0644 ${./host/lib/fenced_launch.py} "$out/lib/fenced_launch.py"
                install -m 0644 ${./host/lib/fenced_policy_projection.py} "$out/lib/fenced_policy_projection.py"
                install -m 0644 ${./host/lib/fenced_reconcile.py} "$out/lib/fenced_reconcile.py"
                install -m 0644 ${./host/lib/fenced_service_reconcile.py} "$out/lib/fenced_service_reconcile.py"
                install -m 0644 ${./host/lib/fenced_home_import.py} "$out/lib/fenced_home_import.py"
                install -m 0644 ${./host/lib/fenced_home_layout.py} "$out/lib/fenced_home_layout.py"
                install -m 0644 ${./host/lib/fenced_home_layout_helper.py} "$out/lib/fenced_home_layout_helper.py"
                install -m 0644 ${./host/home-layout.json} "$out/lib/home-layout.json"
                install -m 0644 ${./host/lib/fenced_guidance.py} "$out/lib/fenced_guidance.py"
                mkdir -p "$out/lib/guidance-extras"
                ${lib.concatMapStrings (dir: if builtins.pathExists (dir + "/agent-context.md") then ''
                  mkdir -p "$out/lib/guidance-extras/${builtins.baseNameOf dir}"
                  cp ${dir}/agent-context.md "$out/lib/guidance-extras/${builtins.baseNameOf dir}/"
                  for file in ${dir}/model-capability.json ${dir}/agent-guidance.json; do
                    if [ -f "$file" ]; then cp "$file" "$out/lib/guidance-extras/${builtins.baseNameOf dir}/"; fi
                  done
                  if [ -d ${dir}/skills ]; then
                    cp -R ${dir}/skills "$out/lib/guidance-extras/${builtins.baseNameOf dir}/"
                  fi
                '' else "") extraDirs}
                install -m 0644 ${./host/lib/fenced_context.py} "$out/lib/fenced_context.py"
                install -m 0644 ${./host/lib/fenced_model.py} "$out/lib/fenced_model.py"
                install -m 0644 ${./host/lib/fenced_state.py} "$out/lib/fenced_state.py"
                install -m 0644 ${./host/lib/fenced_observe.py} "$out/lib/fenced_observe.py"
                install -m 0644 ${./host/lib/fenced_live.py} "$out/lib/fenced_live.py"
                install -m 0644 ${./host/lib/fenced_attach.py} "$out/lib/fenced_attach.py"
                install -m 0644 ${./host/lib/fenced_list.py} "$out/lib/fenced_list.py"
                install -m 0644 ${./host/lib/fenced_pools.py} "$out/lib/fenced_pools.py"
                install -m 0644 ${./host/lib/fenced_container_logs.py} "$out/lib/fenced_container_logs.py"
                install -m 0644 ${./host/lib/fenced_managed_services.py} "$out/lib/fenced_managed_services.py"
                install -m 0644 ${./host/lib/fenced_agent_clis.py} "$out/lib/fenced_agent_clis.py"
                install -m 0644 ${./scripts/agent-cli-home.py} "$out/lib/agent-cli-home.py"
                install -m 0644 ${./host/lib/fenced_check.py} "$out/lib/fenced_check.py"
                install -m 0644 ${./host/lib/fenced_service_init.py} "$out/lib/fenced_service_init.py"
                install -m 0644 ${./extras/agent-public-api-runtime/schema.py} "$out/lib/host-extras/public-api-schema.py"
                install -m 0644 ${./host/lib/fenced_environment.py} "$out/lib/fenced_environment.py"
                ${lib.concatMapStrings (dir: if builtins.pathExists (dir + "/host-profile.json") then "install -m 0644 ${dir}/host-profile.json $out/lib/host-extras/${builtins.baseNameOf dir}.json\n" else "") extraDirs}
                ${lib.concatMapStrings (dir: if builtins.pathExists (dir + "/host-profile.py") then "install -m 0644 ${dir}/host-profile.py $out/lib/host-extras/${builtins.baseNameOf dir}.py\n" else "") extraDirs}
                install -m 0644 ${./host/lib/fenced_services.py} "$out/lib/fenced_services.py"
                install -m 0644 ${./host/lib/fenced-seed.js} "$out/lib/fenced-seed.js"
                ${lib.concatMapStrings (installFile "0755" "bin") commands}
                ${lib.concatMapStrings (installFile "0644" "bin/run-shell.d") hooks}
                patchShebangs "$out/bin"
                for command in ${lib.escapeShellArgs names}; do
                  wrapProgram "$out/bin/$command" --prefix PATH : ${lib.escapeShellArg toolPath}
                done
              '';
            };
          info = pkgs.writeShellScriptBin "fenced-host-info" ''
            set -eu
            printf 'Host tool system: %s\n' ${lib.escapeShellArg system}
            for tool in bash git tmux nvim python3 rsync make docker ssh; do
              printf '%s: %s\n' "$tool" "$(command -v "$tool")"
            done
            bash --version | head -n 1
            git --version
            tmux -V
            nvim --version | head -n 1
            python3 --version
            rsync --version | head -n 1
            make --version | head -n 1
            docker --version
            ssh -V 2>&1
          '';
          shell = pkgs.mkShellNoCC {
            packages = tools ++ [ launchersPackage info ];
            shellHook = ''
              # Run after the caller's interactive startup files; no host mutation.
              export PATH="${launchersPackage}/bin:${info}/bin:${toolPath}:$PATH"
              export FENCED_HOST_SYSTEM=${lib.escapeShellArg system}
            '';
          };
          smoke = pkgs.runCommand "fenced-host-launcher-check" {
            nativeBuildInputs = tools ++ [ launchersPackage ];
          } ''
            run-shell --help >/dev/null
            story-shell --help >/dev/null
            meta-shell --help >/dev/null
            story-setup --help >/dev/null
            agent-status --help >/dev/null
            fenced-doctor --help >/dev/null
            fenced-harness --help >/dev/null
            fenced-model --help >/dev/null
            ${lib.concatMapStrings (path: "test -f ${launchersPackage}/bin/run-shell.d/${builtins.baseNameOf path}\n") hooks}
            touch "$out"
          '';
        in { inherit shell launchersPackage info smoke; };
      environments = forSystems environment;
    in {
      devShells = forSystems (system: {
        default = environments.${system}.shell;
        host = environments.${system}.shell;
      });
      packages = forSystems (system: {
        default = environments.${system}.launchersPackage;
        host-launchers = environments.${system}.launchersPackage;
        host-info = environments.${system}.info;
      });
      checks = forSystems (system: {
        launchers = environments.${system}.smoke;
      });
    };
}
