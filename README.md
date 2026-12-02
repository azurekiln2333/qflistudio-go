# QFLIGoShift
English | [简体中文](docs/README.zh-CN.md) | [繁體中文](docs/README.zh-TW.md)

QFLIGoShift is a Go learning and editing app for people who study Go and work with Go projects. Tutorials and editing tools work offline.

## Screenshot

![QFLIGoShift terminal running Go programs](docs/terminal.png)

## Features

- Study Go with tutorials and examples included in the app.
- Copy example code or import it into a local project.
- Edit Go files with syntax highlighting and file navigation.
- Run Go programs and view output in the in-app terminal.
- Format source code and inspect imports and declarations.
- Review project dependencies and local replacements in Go module files.
- Generate Go structs from JSON objects.
- Debug Go programs with breakpoints, stepping, call stacks, and variables.

## Platforms

- Android, HarmonyOS, and iOS use the built-in Go interpreter.
- Windows, Linux, and macOS use an installed official Go SDK.

## Getting started

1. Open the tutorials or examples in the app.
2. Create a local Go project or import an example.
3. Edit and save a Go source file.
4. Run the selected Go program and view its output in the terminal.

## Privacy

Lessons and examples ship with the app. HarmonyOS requests Internet and clipboard-read permissions, and Go programs can access the network.

## Not supported

- The web version does not run Go programs.
- The mobile interpreter does not download Go modules.

## Related projects

Explore [QFLIStudio](https://github.com/azurekiln2333/qflistudio-next), another QFLIStudio app, and [QFLIStudio Core](https://github.com/azurekiln2333/qflistudio-core), the shared app foundation.

## License

The app is licensed under GNU GPL v3.0 ([LICENSE](LICENSE)). Third-party notices cover Go and Yaegi ([Go notice](assets/licenses/go.txt), [Yaegi notice](assets/licenses/yaegi.txt)).

Developer documentation: [docs/development.md](docs/development.md)
