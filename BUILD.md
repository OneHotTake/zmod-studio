# Build from source

This repository contains the companion, adapters, user presets for the K2 Plus, and all local source changes to two upstream projects as Git patches. Upstream source is pinned below. No vendor networking binaries, credentials or compiled slicers are distributed. Keep upstream copyright notices and licenses with derived distributions. This independent project has no vendor endorsement.

## Native Studio

In an empty build directory, set REPO to the absolute path of this checkout.

```sh
git clone --depth 1 --branch v02.09.02.65 https://github.com/bambulab/BambuStudio.git studio
test "$(git -C studio rev-parse HEAD)" = 7aff212e8ab491fb29065973e65de5e5fe0918b8
git -C studio apply --check "$REPO/integrations/bambu-studio.patch"
git -C studio apply "$REPO/integrations/bambu-studio.patch"
```

Use [the pinned upstream build instructions](https://github.com/bambulab/BambuStudio/tree/v02.09.02.65) for dependencies and platform setup. Studio uses its own settings directory with the suffix -ZMod. MakerWorld access may require signing in separately. Check that the active profile folder still contains your local presets after signing in.

On Apple Silicon the reference build used Xcode, CMake 3.31, Ninja and the matching arm64 dependencies. To build the dependencies locally, run from the directory containing studio. A full source dependency build can take considerable time and disk space.

```sh
cmake -S studio/deps -B deps -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 -DDESTDIR="$PWD/build/arm64/BambuStudio_deps"
cmake --build deps --parallel 4
bash "$REPO/scripts/macos/configure.sh"
bash "$REPO/scripts/macos/compile.sh"
```

The tested machine used a cached upstream arm64 dependency archive with relocated SDK and wx paths and rebuilt the tagged OpenMeshCraft wrapper. The clean dependency build above has not been verified from scratch. Check that the prefix contains the matching OpenMeshCraft headers and libraries before configuring Studio.

For an optional local install, read and run `bash "$REPO/scripts/macos/package.sh"`. It copies to ~/Applications/Bambu Studio Z-Mod.app, refuses to replace an existing app, changes the bundle identifier, removes default file and URL claims and uses ad hoc signing. Keep the build prefix available for linked libraries. This is a development build. To uninstall, quit and remove only that app and its separate settings after backing them up.

## Optional Creator 5 integration

```sh
git clone https://github.com/jhicken/flashforge-bambu-bridge.git bridge
git -C bridge checkout --detach b34d12e0fa9ceb01dba8d4894be02eebb5d56471
git -C bridge apply --check "$REPO/integrations/device.patch"
git -C bridge apply "$REPO/integrations/device.patch"
export PYTHONPATH="$PWD/bridge"
```

See [the pairing and review instructions](integrations/README.md). The adapter expects an existing owner-only Creator 5 Pro LAN pairing file. It cannot create a pairing.

## Offline tests

In this repository, with a fresh Python 3.11+ virtual environment active and PYTHONPATH set as above, run the following commands. The first two suites also work without the bridge checkout.

```sh
python -m pip install '.[k2]'
python -m unittest discover -s tests
python -m unittest discover -s integrations/k2
PYTHONPATH="tests:integrations:$PYTHONPATH" python -m unittest test_creator5
```
