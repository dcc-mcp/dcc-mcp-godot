# Changelog

## [0.16.2](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.16.1...v0.16.2) (2026-12-26)


### Documentation

* refresh the generated DCC Buddy host matrix pointer ([#133](https://github.com/dcc-mcp/dcc-mcp-godot/issues/133)) ([87d1729](https://github.com/dcc-mcp/dcc-mcp-godot/commit/87d172947256f520c3845558b08e8e6486f7e495))

## [0.16.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.16.0...v0.16.1) (2026-12-20)


### Bug Fixes

* fall back safely when install schema reads fail ([821e9e1](https://github.com/dcc-mcp/dcc-mcp-godot/commit/821e9e137f5dccc8a2679a84bf1ad5404ec59561))
* fall back safely when install schema reads fail ([5f7e6a0](https://github.com/dcc-mcp/dcc-mcp-godot/commit/5f7e6a0d2f6789a3ccf99425b06aca15f60738ab))

## [0.16.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.15.0...v0.16.0) (2026-12-17)


### Features

* add C#/.NET script toolset for Godot ([d82b6a4](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d82b6a4b674be4161b82d00fcee17798c39404d5))
* add C#/.NET script toolset for Godot ([1578c65](https://github.com/dcc-mcp/dcc-mcp-godot/commit/1578c6552e3b20812b67845d90feab5764a24230))


### Bug Fixes

* align C# build contract with documented schema ([c45a44c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c45a44cc2f1a52ada2d7ea60764e2769555c8353))

## [0.15.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.14.0...v0.15.0) (2026-12-12)


### Features

* capture offscreen 2D controls by reframing the editor view ([08c598d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/08c598d89d2267f90367f6f837ac4ef6671197d6))
* refresh DCC Buddy branding for Godot Engine ([3750a8c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/3750a8ccf602b60775b96d8b8fde221db775518c))
* refresh DCC Buddy branding for Godot Engine ([c471ccc](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c471ccc0bbcde8f2c8d5ace2e7cb6fab1c692245))


### Bug Fixes

* restore first-import icons and sync agent guides ([e43f08c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e43f08c0e2077b272a82fe4abf8b0864afc44b56))

## [0.14.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.13.0...v0.14.0) (2026-12-11)


### Features

* **security:** confine writes, authenticate bridge, verify addon integrity ([22bb57f](https://github.com/dcc-mcp/dcc-mcp-godot/commit/22bb57fe765a8b5d543cf5549eac3b68ad20720a))


### Bug Fixes

* **security:** address confirmed review findings on bridge and addon integrity ([0b4ed21](https://github.com/dcc-mcp/dcc-mcp-godot/commit/0b4ed219a77120776a8df7e2b745cfa6bf270728))

## [0.13.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.12.1...v0.13.0) (2026-12-11)


### Features

* add atomic batch_execute with rollback ([c067fca](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c067fca4c25f7933e1669f45e8af661075243b48))
* add atomic batch_execute with rollback ([7408a60](https://github.com/dcc-mcp/dcc-mcp-godot/commit/7408a60205b10293953f9d92f371c1bea70663fa))
* add headless GUT/gdUnit4 project test runner ([c8d3c67](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c8d3c674fdd2c40b4799cb71f5cc18bad9134e68))
* add headless GUT/gdUnit4 project test runner tool ([463a8b6](https://github.com/dcc-mcp/dcc-mcp-godot/commit/463a8b6c5d588a981f4b2e189c35c0f41cf429e8))
* add in-editor GDScript test-suite API (test_run) ([9605eeb](https://github.com/dcc-mcp/dcc-mcp-godot/commit/9605eeb1fa72d5744504c049878372a10da924a5))
* add in-editor GDScript test-suite API (test_run) ([8a05aa2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8a05aa21b643f50875032698885775318d3c1cca))
* add in-editor MCP client configuration ([284db72](https://github.com/dcc-mcp/dcc-mcp-godot/commit/284db72986ef0405879ff96c747bc4e5be0c719d))
* add in-editor MCP client configuration tool ([93b72e3](https://github.com/dcc-mcp/dcc-mcp-godot/commit/93b72e374b51e085cb12213549648bcc4ad61763))
* distribute standalone addon archive with receipt adoption ([#116](https://github.com/dcc-mcp/dcc-mcp-godot/issues/116)) ([ee8e17e](https://github.com/dcc-mcp/dcc-mcp-godot/commit/ee8e17e6ba1af57dadabb52ce8af612f0045b79a))
* fill authoring gaps for CSG, GridMap, Camera2D and filesystem ([#120](https://github.com/dcc-mcp/dcc-mcp-godot/issues/120)) ([e8fee7d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e8fee7d1db6b9bff7b0aca84cbfda143005f71c2))
* reduce always-loaded tool surface and add read-only resources ([fc80ee0](https://github.com/dcc-mcp/dcc-mcp-godot/commit/fc80ee053930071b6c767eea3c00c44d75b8bf76))


### Bug Fixes

* **client-config:** align loopback validation and unblock preview probe ([a55c1f3](https://github.com/dcc-mcp/dcc-mcp-godot/commit/a55c1f3e246a1d7770e4ef8e8e324f450dddc3fa))
* **client-config:** scope docs calls to Godot and invalidate stale panel snippets ([f014757](https://github.com/dcc-mcp/dcc-mcp-godot/commit/f014757c30106637c9fa814ab7173bf618f748d5))
* correct gdUnit4 CLI, framework selection, and bounded log capture ([eb643d2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/eb643d22b26cacdb52a794eac1da4cb52b7e3d99))
* enforce log byte bound after decoding non-UTF-8 output ([fdf816c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/fdf816cf932a15230684373975e430cf9bd2db7d))
* guard unavailable editor screenshot textures ([b5d21f8](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b5d21f815abde2d9600d4dea5b2ccb7d35a014c2))
* harden batch_execute rollback and Godot 4.4 compatibility ([daf7b02](https://github.com/dcc-mcp/dcc-mcp-godot/commit/daf7b029e69035d06277a8038cda6b9cd1d458d4))
* honor domain exclusion in discovery and repair editor selection writes ([7a31944](https://github.com/dcc-mcp/dcc-mcp-godot/commit/7a31944c2f5533d600542d8ea2a9f3f310ffff32))
* invalidate stale editor state cache and make stub hiding opt-in ([10753a2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/10753a2f3266e29a192bc95aad043d6c35458c23))
* keep batch replay compatible with Godot 4.4 create_action ([08e178c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/08e178c9020b843df2d1899a2d469bbd31f8505a))
* keep editor undo history in sync on batch rollback ([7a5a1ef](https://github.com/dcc-mcp/dcc-mcp-godot/commit/7a5a1efd53aa22ca27dd64878727fb878e6460de))
* reject invalid viewport texture handles ([630bf07](https://github.com/dcc-mcp/dcc-mcp-godot/commit/630bf076c4f97085ae43b310bf6cda529302223e))
* skip headless editor screenshots ([b6a37d1](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b6a37d1abd12d9ae229eeed78515a21538528b31))
* **test_run:** report runtime errors and after_all assertion failures ([c25a915](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c25a915d2b21b7187666bda6a566d536167aa76e))
* **test_run:** use [@tool](https://github.com/tool) suites and collect cleanup assertions ([6650d0d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/6650d0dcc3e103531ea24fb397f79e0ba543b7b7))

## [0.12.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.12.0...v0.12.1) (2026-12-04)


### Documentation

* align CLI guidance and raise Core floor to 0.22.2 ([d1b8ea6](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d1b8ea65ee4b4123269617455fc22c36d187540c))
* refresh the generated DCC-MCP host matrix pointer ([#110](https://github.com/dcc-mcp/dcc-mcp-godot/issues/110)) ([48a7350](https://github.com/dcc-mcp/dcc-mcp-godot/commit/48a73501ec35eb9820a32a6ae774d4bbea44d906))

## [0.12.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.11.0...v0.12.0) (2026-11-20)


### Features

* qualify roguelike workflow ([#108](https://github.com/dcc-mcp/dcc-mcp-godot/issues/108)) ([6538eed](https://github.com/dcc-mcp/dcc-mcp-godot/commit/6538eed02f712ac7fcdb3c03712fecd2c8a11bf4))


### Bug Fixes

* qualify export job evidence contract ([#106](https://github.com/dcc-mcp/dcc-mcp-godot/issues/106)) ([9a2daf2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/9a2daf29ec44a82def8840ff75d76c62e80587a6))

## [0.11.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.10.1...v0.11.0) (2026-11-20)


### Features

* capture distinct runtime frames ([#104](https://github.com/dcc-mcp/dcc-mcp-godot/issues/104)) ([9791690](https://github.com/dcc-mcp/dcc-mcp-godot/commit/979169002cf46537f21404ee4cb3d0d9ccd1f3a9))

## [0.10.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.10.0...v0.10.1) (2026-11-20)


### Bug Fixes

* negotiate bounded wire capacity ([#86](https://github.com/dcc-mcp/dcc-mcp-godot/issues/86)) ([da92e46](https://github.com/dcc-mcp/dcc-mcp-godot/commit/da92e46ed9dcb078d8710a87b849f23abfd1a2f8))

## [0.10.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.12...v0.10.0) (2026-11-20)


### Features

* add Godot DCC-MCP status menu ([#102](https://github.com/dcc-mcp/dcc-mcp-godot/issues/102)) ([b414177](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b4141772576d8ed6acd1ed4d90aefb9af95fd2f8))
* add layered native magic sound cues ([40b6542](https://github.com/dcc-mcp/dcc-mcp-godot/commit/40b6542b1be1bb94aae0d294254b77cbbeeafe2a))
* add Phantom Camera Godot skill ([cf6a686](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cf6a686b57838785bf11b9ec988140cf2641fb3d))
* add Phantom Camera Godot skill ([2f7dda9](https://github.com/dcc-mcp/dcc-mcp-godot/commit/2f7dda93d9bc12f658cb69010614c2f5abf3cba2))
* add Phantom Camera Godot skill ([e887a66](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e887a6647b5f694ca22a5063cb0321da44dccaf1))
* add reusable shader and combat vfx skills ([2123653](https://github.com/dcc-mcp/dcc-mcp-godot/commit/2123653277b197619e15dc7f0da290c9912acb67))
* layer spell auras and expose native cue gain ([b89e7c3](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b89e7c3b0be97f0013890f0a9b264dd49e654854))
* refine mage motion and ritual presentation ([dc33945](https://github.com/dcc-mcp/dcc-mcp-godot/commit/dc339456d6671ba39c47edd1a4f25381211f0539))
* synchronize spell audio and document shader reuse ([1d9386f](https://github.com/dcc-mcp/dcc-mcp-godot/commit/1d9386f2380eed494a96f8b0a76280f1de35509d))


### Bug Fixes

* add explicit Phantom Camera skill entrypoints ([8dbc178](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8dbc1785029157140bc55f82255f9781590adb2f))
* add explicit Phantom Camera skill entrypoints ([308dd73](https://github.com/dcc-mcp/dcc-mcp-godot/commit/308dd73586bd4abb8492f4306735794aa44f250d))
* add explicit Phantom Camera skill entrypoints ([8f9d651](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8f9d651b2e3769328fceb2c97cfdf8aead456b67))
* avoid recursive global class fallback ([ac10b58](https://github.com/dcc-mcp/dcc-mcp-godot/commit/ac10b58d07177f30e07431e84f82155d9e557510))
* bind Phantom Camera tools to explicit entrypoints ([a02ef0a](https://github.com/dcc-mcp/dcc-mcp-godot/commit/a02ef0a92f9d3dbd2dc0aa883f444ce7475f9194))
* **ci:** retain Python 3.9 coverage and refresh host matrix ([cb1614e](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cb1614ee7ad42605665287ecbe529f43ee043f90))
* correct Phantom Camera skill dispatch syntax ([c77dc10](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c77dc1063a1b8753d0a4f36fe846261138db2b30))
* include verified Phantom Camera v0.11.0.4 ([43a67d3](https://github.com/dcc-mcp/dcc-mcp-godot/commit/43a67d38b7ddd46882fa0a571629faf7f64184a7))
* instantiate Godot global script node classes ([9332cc6](https://github.com/dcc-mcp/dcc-mcp-godot/commit/9332cc639c3b7557e49f8c4b58921eec17c03122))
* map each Phantom Camera tool to its entrypoint ([9685701](https://github.com/dcc-mcp/dcc-mcp-godot/commit/96857016bb60fca7d13651fa9df3058824fc2868))
* parent PhantomCamera3D under its host ([9545357](https://github.com/dcc-mcp/dcc-mcp-godot/commit/9545357d14b8abff7de900f999e537b679372c57))
* pin Phantom Camera installer to verified tags ([fe08dc1](https://github.com/dcc-mcp/dcc-mcp-godot/commit/fe08dc1e757a1789674654aae4540f402d43c316))
* preserve authored mage casting motion ([765185b](https://github.com/dcc-mcp/dcc-mcp-godot/commit/765185b5fe7010f28dcb70112b6846157099c115))
* respect shader color hints and animation player ownership ([7e8073e](https://github.com/dcc-mcp/dcc-mcp-godot/commit/7e8073e7a3b4f1f9a1f811942128386d380031c8))
* soften the default spell mix ([a604dbb](https://github.com/dcc-mcp/dcc-mcp-godot/commit/a604dbbf351c5ea9bbea85d2033ce77b4180a376))
* use global class fallback when creating nodes ([8b6bfab](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8b6bfabc01740a51a191bfe806b57811170ae2d4))
* use os.sep for Windows archive safety ([2093171](https://github.com/dcc-mcp/dcc-mcp-godot/commit/2093171b01d67d71ee0b652ce832715f1827c4cb))


### Documentation

* document Godot 4.7 Phantom Camera autoload gate ([6e472e2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/6e472e236150ae2451b9c665837a8bccd532cf12))
* document the layered mage study and reuse workflow ([d7f9349](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d7f9349c3ae8ca850a5e01be75cf950b2a26cc4f))
* explain the revised motion and arena recipe ([8e742c5](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8e742c5ad24dc6f67d0e9937a4e2f0d5dec615a9))
* keep shader installation guidance version neutral ([889c59c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/889c59c79f6ee3230180d9f16d280a4cc9b914d8))
* record motion quality and retargeting boundaries ([d525977](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d525977c6480bb1503807025b20b1e69e34844a1))
* record the revised magic sound design ([e69583b](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e69583b9d9dd2309ef78d664efeaf46774a57bec))
* scope Godot 4.7 autoload note to 4.7.1 ([c3b78fc](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c3b78fcd24646ccbdc672ec8c71561e5f3dab403))
* update native mix measurements ([2ef63f5](https://github.com/dcc-mcp/dcc-mcp-godot/commit/2ef63f587b1e2c12b2a0e18886dfd633d7b01736))

## [0.9.12](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.11...v0.9.12) (2026-10-24)


### Bug Fixes

* **input:** persist explicitly requested project action bindings ([#94](https://github.com/dcc-mcp/dcc-mcp-godot/issues/94)) ([31ab29d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/31ab29d61fb667d50c028fd85f2e866b5bdbf8e0))
* **resource:** complete previews through the official callback API ([#93](https://github.com/dcc-mcp/dcc-mcp-godot/issues/93)) ([c59f190](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c59f190e7d8cf5b0892c99321829170f8646c17d))

## [0.9.11](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.10...v0.9.11) (2026-10-24)


### Bug Fixes

* **animation:** validate typed keys and reject failed insertion ([cc4ca70](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cc4ca705b92bad82b830f3fe455e19a9c5cb1c9b))
* call the mirror study reflection in native UI ([92eaf18](https://github.com/dcc-mcp/dcc-mcp-godot/commit/92eaf18983933c8c37380280ae9a465ec5da5888))
* require early Godot packaging readiness checks ([3142cac](https://github.com/dcc-mcp/dcc-mcp-godot/commit/3142caccb100ccc5bf5b81025edc88c826dad3a3))

## [0.9.10](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.9...v0.9.10) (2026-10-21)


### Bug Fixes

* align export teardown wait and probe change coverage ([f2246a3](https://github.com/dcc-mcp/dcc-mcp-godot/commit/f2246a378067c0617a43f05928f842d4c3b3b034))

## [0.9.9](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.8...v0.9.9) (2026-10-18)


### Documentation

* refresh the generated DCC-MCP host matrix pointer ([86354c0](https://github.com/dcc-mcp/dcc-mcp-godot/commit/86354c03621e2e24a24908fbe01e3cbd832d12a8))

## [0.9.8](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.7...v0.9.8) (2026-10-12)


### Bug Fixes

* use event-local pointer coordinates for queued input ([d5bd67b](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d5bd67b053a9961a2a69dacf38be59de93d6ae1f))


### Documentation

* refresh the generated DCC-MCP host matrix pointer ([250e943](https://github.com/dcc-mcp/dcc-mcp-godot/commit/250e94311166b88ff4f3c84de1d536ec3a5abe6a))

## [0.9.7](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.6...v0.9.7) (2026-10-12)


### Bug Fixes

* **install:** preserve selected virtualenv interpreter ([c23a67f](https://github.com/dcc-mcp/dcc-mcp-godot/commit/c23a67f1983a60daa0a5dcf5b8fe9dfedcc304ac))

## [0.9.6](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.5...v0.9.6) (2026-10-10)


### Bug Fixes

* **project_settings:** serialize PackedStringArray as a JSON array ([#72](https://github.com/dcc-mcp/dcc-mcp-godot/issues/72)) ([67de9c5](https://github.com/dcc-mcp/dcc-mcp-godot/commit/67de9c576fe14cfb428a5262d98d7a151c554fd4))

## [0.9.5](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.4...v0.9.5) (2026-10-08)


### Bug Fixes

* **validate_script:** reject a whitespace-only source even with a path ([#71](https://github.com/dcc-mcp/dcc-mcp-godot/issues/71)) ([d6ac880](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d6ac8806bd2270f8add22f085897563e42f49c93))


### Documentation

* **readme:** add the generated DCC-MCP host matrix pointer ([#66](https://github.com/dcc-mcp/dcc-mcp-godot/issues/66)) ([72558dd](https://github.com/dcc-mcp/dcc-mcp-godot/commit/72558dd6885ca0bc5e82648b0961e1f67d3c04a7))

## [0.9.4](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.3...v0.9.4) (2026-10-05)


### Bug Fixes

* **godot:** reject whitespace-only source in validate_script ([8dc0188](https://github.com/dcc-mcp/dcc-mcp-godot/commit/8dc0188babecc67882200229bd45068c619af74a))
* **godot:** reject whitespace-only source in validate_script ([3ccf663](https://github.com/dcc-mcp/dcc-mcp-godot/commit/3ccf663123a0063b3c6b2c1d66fafc8c5f4592cd))
* **godot:** resolve validate_script script_path alias and reject empty paths ([b2fc12c](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b2fc12cd5c1e831af6b1f7bdcacc8c56e83c5cdf))
* **godot:** resolve validate_script script_path alias and reject empty paths ([796e607](https://github.com/dcc-mcp/dcc-mcp-godot/commit/796e607583691b1a46b6473d6d5d9d9883ce2bbe)), closes [#37](https://github.com/dcc-mcp/dcc-mcp-godot/issues/37)
* **scene-preview:** correct preview contract wording and serialize tool descriptions ([909fa5e](https://github.com/dcc-mcp/dcc-mcp-godot/commit/909fa5e4278f18900b3b9f9e54d7e56679bf7ad7))
* **scene-preview:** correct render_scene_preview contract wording and serialize tool descriptions ([f2ebb79](https://github.com/dcc-mcp/dcc-mcp-godot/commit/f2ebb79fe6dff7c6703d110b48d77f60ccca78ff))


### Documentation

* **scene-preview:** publish the render_scene_preview contract and platform matrix ([#60](https://github.com/dcc-mcp/dcc-mcp-godot/issues/60)) ([cf8c0ae](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cf8c0aeb962a493ffdb7719424f4ec3da7e33b0b))

## [0.9.3](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.2...v0.9.3) (2026-10-04)


### Documentation

* correct the typed action result envelope note and harden the smoke verify ([#56](https://github.com/dcc-mcp/dcc-mcp-godot/issues/56)) ([ccd7dcf](https://github.com/dcc-mcp/dcc-mcp-godot/commit/ccd7dcf4b97a48364c8e4a374679fa34ebdddec0))

## [0.9.2](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.1...v0.9.2) (2026-10-04)


### Bug Fixes

* read the report schema version through Core's own API ([#51](https://github.com/dcc-mcp/dcc-mcp-godot/issues/51)) ([1d628b5](https://github.com/dcc-mcp/dcc-mcp-godot/commit/1d628b5cb526c66e10bd48434c587138900ff6ed))

## [0.9.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.9.0...v0.9.1) (2026-10-02)


### Bug Fixes

* **scene-tree:** honour scene_path in get_scene_tree instead of silently returning the edited scene ([#49](https://github.com/dcc-mcp/dcc-mcp-godot/issues/49)) ([cf5f0b6](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cf5f0b64b7b80f0cc2d8463be8d043abe7031eb6))
* **screenshot:** read the staged preview pixels once ([#47](https://github.com/dcc-mcp/dcc-mcp-godot/issues/47)) ([787780d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/787780daa67df446dbc972290878094d2dec7846))

## [0.9.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.8.1...v0.9.0) (2026-09-29)


### Features

* render scene previews from an unattended windowed host ([e49154b](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e49154b7fd9c26fbbe0a97f41f6568d29f14c944))


### Bug Fixes

* **install:** emit the Install SOP document schema version, not the artifact revision ([2aa6112](https://github.com/dcc-mcp/dcc-mcp-godot/commit/2aa61127a776d908b151d50ad98822b8b5757285))

## [0.8.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.8.0...v0.8.1) (2026-09-22)


### Bug Fixes

* **bridge:** deterministic guarded-commit cleanup on terminal timeout ([46155f0](https://github.com/dcc-mcp/dcc-mcp-godot/commit/46155f074b5216142388cf67d82e7ab5cfa091ba))
* **ci:** wait on gameplay liveness for the runtime peer ([#40](https://github.com/dcc-mcp/dcc-mcp-godot/issues/40)) ([d57eff7](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d57eff7602fc4db56c399a95384c6422b569d86f))


### Documentation

* add canonical agent quickstart ([#35](https://github.com/dcc-mcp/dcc-mcp-godot/issues/35)) ([f010245](https://github.com/dcc-mcp/dcc-mcp-godot/commit/f0102453b23333d687b37b21cc3b614ff941407e))

## [0.8.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.7.1...v0.8.0) (2026-09-08)


### Features

* add Godot build size optimization skill ([cac09a1](https://github.com/dcc-mcp/dcc-mcp-godot/commit/cac09a1db307ef9867fbb3625ca35d7d4ec4c508))


### Bug Fixes

* fence typed action host commits ([65d7447](https://github.com/dcc-mcp/dcc-mcp-godot/commit/65d74473ab0ec7182502b0779bade285506c7559))
* support profile generation on Python 3.9 ([1006e36](https://github.com/dcc-mcp/dcc-mcp-godot/commit/1006e362651001351dee50554347a274e9b08dc9))

## [0.7.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.7.0...v0.7.1) (2026-08-29)


### Performance Improvements

* enforce budgets for Godot built-in captures and reads ([#30](https://github.com/dcc-mcp/dcc-mcp-godot/issues/30)) ([01068f1](https://github.com/dcc-mcp/dcc-mcp-godot/commit/01068f1ce9d3224379c5b9ba839a5c955de3e2a5))

## [0.7.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.6.0...v0.7.0) (2026-08-28)


### Features

* harden typed Godot playtest actions ([68f01e2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/68f01e2ebd324734f3ada38ec999925146089211))

## [0.6.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.5.1...v0.6.0) (2026-08-27)


### Features

* add Godot install lifecycle ([258f957](https://github.com/dcc-mcp/dcc-mcp-godot/commit/258f9573921f7f5ae59d20a1f397cff110e91ca4))


### Bug Fixes

* bind Godot config recovery state ([304f2f0](https://github.com/dcc-mcp/dcc-mcp-godot/commit/304f2f0a3b81483aafec1581d724678fea56ef9a))
* bind Godot filesystem mutation boundaries ([4866920](https://github.com/dcc-mcp/dcc-mcp-godot/commit/4866920170cd3f6851abc5ec96dc8740bf5412fc))
* defer Godot addon backup cleanup ([e26b93a](https://github.com/dcc-mcp/dcc-mcp-godot/commit/e26b93af63c4cf11e954e3a9bd3febd8609e9935))
* harden Godot config recovery transaction ([413b93a](https://github.com/dcc-mcp/dcc-mcp-godot/commit/413b93af215a8041781465123d3e6d16ffbecfcb))
* harden Godot config transactions ([ea29404](https://github.com/dcc-mcp/dcc-mcp-godot/commit/ea294046849a32b91cb0c008c5db4bfd82239a42))
* harden Godot install transactions ([1999e53](https://github.com/dcc-mcp/dcc-mcp-godot/commit/1999e53a9c809a386dfc238088f76c2370d26df9))
* preserve Godot transaction user data ([98a93d8](https://github.com/dcc-mcp/dcc-mcp-godot/commit/98a93d80a0673414a78557d65b1ea7d13e217a62))
* release Godot bridge reads from main affinity ([941c300](https://github.com/dcc-mcp/dcc-mcp-godot/commit/941c300f064f6f370922e26ee9a76749d7ac1d13))
* serialize Godot screenshot publication ([d579729](https://github.com/dcc-mcp/dcc-mcp-godot/commit/d5797291f82fd507aa2c0b0282c82d76cd7fff46))

## [0.5.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.5.0...v0.5.1) (2026-08-26)


### Bug Fixes

* keep idle Godot bridge ready ([0d9a040](https://github.com/dcc-mcp/dcc-mcp-godot/commit/0d9a0403585f6f4b4a4248a304a0a7f0eb9dc2ce))

## [0.5.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.4.2...v0.5.0) (2026-08-24)


### Features

* add cross-platform Godot packaging guidance ([5e7b2d2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/5e7b2d25dd247e7125c89ab6d8ea12181ec7f525))


### Bug Fixes

* publish live Godot scene context ([0e7e4db](https://github.com/dcc-mcp/dcc-mcp-godot/commit/0e7e4db9c2a216889040e8ee69acb3fbfed0373a))


### Performance Improvements

* bound Godot main-thread work ([38f1749](https://github.com/dcc-mcp/dcc-mcp-godot/commit/38f1749d2507cc5480b0b9c1a4b445b8a3b3c0e0))

## [0.4.2](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.4.1...v0.4.2) (2026-08-10)


### Bug Fixes

* support imported PackedScene assets ([#11](https://github.com/dcc-mcp/dcc-mcp-godot/issues/11)) ([4e6873b](https://github.com/dcc-mcp/dcc-mcp-godot/commit/4e6873bdd68e47f65e17155c0733a55aeb539716))

## [0.4.1](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.4.0...v0.4.1) (2026-07-19)


### Documentation

* align agent workflow and branding ([759b3fd](https://github.com/dcc-mcp/dcc-mcp-godot/commit/759b3fdc4e1f8cdba48e0b6a7240b62ed5e65b5f))
* document CLI install and updates ([983e1a2](https://github.com/dcc-mcp/dcc-mcp-godot/commit/983e1a2c3a2cd3bb2d982e23451604611e6aee87))

## [0.4.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.3.0...v0.4.0) (2026-07-16)


### Features

* default adapter instances to dynamic ports ([#6](https://github.com/dcc-mcp/dcc-mcp-godot/issues/6)) ([17580ae](https://github.com/dcc-mcp/dcc-mcp-godot/commit/17580ae012953ce5774702a7d6efd8a726bf62da))

## [0.3.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.2.0...v0.3.0) (2026-07-15)


### Features

* add comprehensive Godot editor capabilities ([b24b49f](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b24b49fdc07aa0c8279ffa1cca6e4afa5ba67a53))
* add reusable asset package installation ([45c5a37](https://github.com/dcc-mcp/dcc-mcp-godot/commit/45c5a3771209157534daeea90768ec5d8f880331))


### Bug Fixes

* provide display for Linux Godot smoke ([3634a3d](https://github.com/dcc-mcp/dcc-mcp-godot/commit/3634a3db3c5849e495a97c9d41f1dc94a9d01d4c))
* report live Godot bridge readiness ([0dfaf88](https://github.com/dcc-mcp/dcc-mcp-godot/commit/0dfaf8862b048580c663f84dd08e7c611f9da531))

## [0.2.0](https://github.com/dcc-mcp/dcc-mcp-godot/compare/v0.1.0...v0.2.0) (2026-07-14)


### Features

* add Godot MCP adapter and roguelike workflow ([522c2f9](https://github.com/dcc-mcp/dcc-mcp-godot/commit/522c2f97abe8369bd34c7ab2f2f6a8c606f6a8d7))


### Bug Fixes

* require graceful core bridge shutdown ([b89dd69](https://github.com/dcc-mcp/dcc-mcp-godot/commit/b89dd6953d8eaafb6c5150eb54b03215c6bc859c))

## Changelog

All notable changes to this project are documented here.
