// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
import type { Plugin } from 'vite';

const GENERATED_ATTRIBUTES = '* -diff linguist-generated=true\n';

/** 在构建产物目录内生成 .gitattributes，随产物自身声明为生成文件。 */
export function generatedAttributes(): Plugin {
  return {
    name: 'lectora-generated-attributes',
    generateBundle() {
      this.emitFile({
        type: 'asset',
        fileName: '.gitattributes',
        source: GENERATED_ATTRIBUTES,
      });
    },
  };
}
